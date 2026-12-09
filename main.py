import asyncio
import logging
import os
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from telethon import TelegramClient, events, Button, functions, types, utils, errors
from rules import eligible, flags

BASE = Path(__file__).resolve().parent
load_dotenv(BASE / '.env')
DATA = Path(os.getenv('DATA_DIR') or os.getenv('RAILWAY_VOLUME_MOUNT_PATH') or str(BASE))
DATA.mkdir(parents=True, exist_ok=True)
TZ = timezone(timedelta(hours=3))
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s',
                    handlers=[logging.FileHandler(DATA / 'cleaner.log', encoding='utf-8'), logging.StreamHandler()])
logging.getLogger('telethon').setLevel(logging.WARNING)
log = logging.getLogger('cleaner')

def integer(name):
    try:
        return int(os.environ[name])
    except (KeyError, ValueError):
        raise SystemExit(f'Check {name} in .env') from None

def required(name):
    value = os.getenv(name, '').strip()
    if not value or 'CHANGE_ME' in value:
        raise SystemExit(f'Check {name} in .env')
    return value

@dataclass
class Candidate:
    uid: int
    peer: object
    reasons: tuple

@dataclass
class Plan:
    code: str
    created: datetime
    candidates: list

class Cleaner:
    def __init__(self):
        self.owner = integer('OWNER_ID')
        self.channel_id = integer('CHANNEL_ID')
        if self.owner <= 0 or not str(self.channel_id).startswith('-100'):
            raise SystemExit('OWNER_ID must be positive and CHANNEL_ID must start with -100')
        self.channel_ref = os.getenv('CHANNEL_USERNAME', '').strip() or self.channel_id
        self.token = required('BOT_TOKEN')
        if not re.fullmatch(r'\d+:[\w-]+', self.token):
            raise SystemExit('Check BOT_TOKEN format')
        self.bot_id = int(self.token.split(':')[0])
        try:
            self.protected = {self.owner, self.bot_id} | {int(s.strip()) for s in os.getenv('TRUSTED_IDS','').split(',') if s.strip()}
        except ValueError:
            raise SystemExit('TRUSTED_IDS must contain comma-separated numeric IDs') from None
        self.batch = max(1, min(100, integer('MAX_PER_CLEANUP')))
        self.client = TelegramClient(str(DATA / 'bot_session'), integer('API_ID'), required('API_HASH'),
                                     flood_sleep_threshold=0, request_retries=1)
        self.lock = asyncio.Lock()
        self.pending = None
        self.channel = None
        self.cooldown = datetime.min.replace(tzinfo=TZ)

    async def send(self, message, **kwargs):
        await self.client.send_message(self.owner, message, parse_mode=None, **kwargs)

    def flood(self, exc):
        self.cooldown = max(self.cooldown, datetime.now(TZ) + timedelta(seconds=exc.seconds + 2))
        log.warning('Telegram rate limit: %s seconds', exc.seconds)
        return f'أوقف Telegram الطلبات مؤقتاً لمدة {exc.seconds} ثانية. لن نتجاوز الحد.'

    async def resolve_channel(self):
        # Cache may be populated by a new channel post for a private channel.
        entity = await self.client.get_entity(self.channel_ref)
        if not isinstance(entity, types.Channel) or not entity.broadcast:
            raise RuntimeError('Target is not a broadcast channel')
        if utils.get_peer_id(entity) != self.channel_id:
            raise RuntimeError('Channel ID mismatch')
        self.channel = utils.get_input_peer(entity)
        return self.channel

    async def assert_admin(self, channel):
        result = await self.client(functions.channels.GetParticipantRequest(channel, types.InputPeerSelf()))
        part = result.participant
        if not isinstance(part, types.ChannelParticipantAdmin) or not getattr(part.admin_rights, 'ban_users', False):
            raise RuntimeError('Bot must be admin with ban_users permission')

    async def scan(self, scheduled=False):
        if self.lock.locked():
            if not scheduled:
                await self.send('هناك عملية جارية بالفعل.')
            return
        async with self.lock:
            self.pending = None  # old approvals never survive another scan
            if datetime.now(TZ) < self.cooldown:
                await self.send('الفحص مؤجل بسبب حد الطلبات لدى Telegram. حاول بعد انتهاء المدة.')
                return
            try:
                channel = await self.resolve_channel()
                await self.assert_admin(channel)
                full = await self.client(functions.channels.GetFullChannelRequest(channel))
                expected = getattr(full.full_chat, 'participants_count', None)
                seen = set(); candidates = []; protected = 0; unavailable = 0
                async for user in self.client.iter_participants(channel):
                    if user.id in seen:
                        continue
                    seen.add(user.id)
                    role = type(getattr(user, 'participant', None)).__name__
                    if user.id in self.protected or role in ('ChannelParticipantAdmin','ChannelParticipantCreator'):
                        protected += 1
                    elif eligible(user, role, self.protected):
                        try:
                            peer = utils.get_input_peer(user)
                            if not isinstance(peer, types.InputPeerUser):
                                raise ValueError('No usable user peer')
                        except (TypeError, ValueError):
                            unavailable += 1
                            continue
                        candidates.append(Candidate(user.id, peer, flags(user)))
                subset = candidates[:self.batch]
                counts = {label: sum(label in c.reasons for c in candidates) for label in ('Deleted','Fake','Scam')}
                report = ('🛡️ تقرير الفحص ' + ('اليومي' if scheduled else 'اليدوي') + '\n'
                    f'القناة: {self.channel_id}\nالمشتركون المعلنون: {expected if expected is not None else "غير متاح"}\n'
                    f'المفحوصون الفريدون: {len(seen)}\nالحسابات المحمية الظاهرة: {protected}\n'
                    f'المرشحون الفريدون: {len(candidates)}\nDeleted: {counts["Deleted"]} | Fake: {counts["Fake"]} | Scam: {counts["Scam"]}\n'
                    f'مرشحون بلا معرف صالح: {unavailable}\nالعلامات قد تتداخل.\n'
                    'التغطية ليست مضمونة؛ الفحص يقتصر على ما أتاحه Telegram. لم يتم حذف أحد.')
                log.info('Scan: seen=%s expected=%s candidates=%s inaccessible=%s', len(seen), expected, len(candidates), unavailable)
                if subset:
                    code = secrets.token_hex(8)
                    self.pending = Plan(code, datetime.now(TZ), subset)
                    preview = '\n'.join(f'{c.uid}: {", ".join(c.reasons)}' for c in subset[:10])
                    report += (f'\n\nالدفعة المقترحة: {len(subset)} من {len(candidates)}.\n'
                               f'أول {min(10,len(subset))} معرفات:\n{preview}\n'
                               'الموافقة تعني حظر الدفعة من القناة ومنع عودتها حتى رفع الحظر. '
                               'تنتهي الموافقة بعد ساعتين. استخدم /review لمراجعة كامل الدفعة.')
                    await self.send(report, buttons=[[Button.inline(f'تأكيد حظر {len(subset)} حساباً', data=f'yes:{code}'),
                                                      Button.inline('إلغاء', data=f'no:{code}')]])
                else:
                    await self.send(report)
            except errors.FloodWaitError as exc:
                self.pending = None
                await self.send(self.flood(exc) + '\nالفحص غير مكتمل؛ لم يتم حذف أحد.')
            except Exception as exc:
                self.pending = None
                log.warning('Scan failed: %s', type(exc).__name__)
                await self.send(f'تعذر إكمال الفحص ({type(exc).__name__}). لم يتم حذف أحد. تحقق من الإعدادات والصلاحيات.')

    def valid_plan(self):
        return self.pending is not None and datetime.now(TZ) - self.pending.created < timedelta(hours=2)

    async def cleanup(self, code):
        if self.lock.locked():
            await self.send('هناك عملية جارية. لم ينفذ هذا الطلب.')
            return
        async with self.lock:
            if not self.valid_plan() or self.pending.code != code:
                await self.send('الموافقة غير صالحة أو انتهت. أعد الفحص.')
                return
            plan = self.pending
            self.pending = None  # single use, even if any operation fails
            success = skipped = failed = 0; stop = ''
            try:
                if datetime.now(TZ) < self.cooldown:
                    raise RuntimeError('Telegram cooldown active')
                channel = await self.resolve_channel()
                await self.assert_admin(channel)
                for c in plan.candidates:
                    try:
                        if c.uid in self.protected:
                            skipped += 1; continue
                        result = await self.client(functions.channels.GetParticipantRequest(channel, c.peer))
                        # Never trust stale scan flags or an ambiguous role.
                        user = next((u for u in result.users if getattr(u,'id',None)==c.uid), None)
                        role = type(result.participant).__name__
                        if not eligible(user, role, self.protected):
                            skipped += 1; continue
                        await self.client(functions.channels.EditBannedRequest(channel, c.peer,
                            types.ChatBannedRights(until_date=None, view_messages=True)))
                        success += 1
                        log.info('Ban accepted uid=%s reasons=%s', c.uid, ','.join(flags(user)))
                    except errors.UserNotParticipantError:
                        skipped += 1
                    except errors.FloodWaitError as exc:
                        failed += 1; stop = self.flood(exc); break
                    except Exception as exc:
                        failed += 1
                        stop = f'توقف احترازياً عند خطأ {type(exc).__name__}. '
                        log.warning('Cleanup stopped uid=%s error=%s', c.uid, type(exc).__name__)
                        break
                    await asyncio.sleep(1.5)
            except errors.FloodWaitError as exc:
                stop = self.flood(exc)
            except Exception as exc:
                stop = f'لم تبدأ الدفعة: {type(exc).__name__}'
                log.warning('Cleanup setup failed: %s', type(exc).__name__)
            remaining = len(plan.candidates) - success - skipped - failed
            log.info('Cleanup report success=%s skipped=%s failed=%s remaining=%s', success, skipped, failed, remaining)
            await self.send(f'📋 تقرير التنظيف\nالدفعة: {len(plan.candidates)}\nحظر مقبول من Telegram: {success}\n'
                            f'تم تجاوزهم للحماية أو تغير الحالة: {skipped}\nطلبات تعثرت أو غير مؤكدة: {failed}\n'
                            f'لم تتم محاولة معالجتهم: {remaining}\n{stop}\nلا توجد إعادة محاولة تلقائية للحذف. استخدم /scan للفحص من جديد.')

    async def daily(self):
        while True:
            now = datetime.now(TZ)
            next_run = now.replace(hour=9, minute=0, second=0, microsecond=0)
            if next_run <= now:
                next_run += timedelta(days=1)
            await asyncio.sleep((next_run-now).total_seconds())
            try:
                await self.scan(scheduled=True)
            except Exception as exc:
                log.warning('Daily report delivery failed: %s', type(exc).__name__)

    async def run(self):
        await self.client.start(bot_token=self.token)
        me = await self.client.get_me()
        if not me.bot or me.id != self.bot_id:
            await self.client.disconnect()
            raise SystemExit('Session identity mismatch. Stop and remove local bot_session files before retrying.')
        @self.client.on(events.NewMessage(incoming=True))
        async def message(event):
            if not event.is_private:
                return
            if event.sender_id != self.owner:
                return
            command = (event.raw_text or '').strip().split(maxsplit=1)
            cmd = command[0].split('@')[0].lower() if command else ''
            if cmd in ('/start','/help'):
                await self.send('🛡️ Elle Cleaner V0.1\n/scan فحص آمن\n/review مراجعة الدفعة\n/cancel إلغاء الموافقة\n/status حالة البوت\nالفحص يومياً 09:00 بتوقيت اليمن. الحظر بموافقتك فقط.')
            elif cmd == '/scan':
                await self.scan()
            elif cmd == '/review':
                if not self.valid_plan():
                    await self.send('لا توجد دفعة صالحة للمراجعة.')
                else:
                    lines = [f'{c.uid}: {", ".join(c.reasons)}' for c in self.pending.candidates]
                    for i in range(0,len(lines),30):
                        await self.send('دفعة المراجعة:\n'+'\n'.join(lines[i:i+30]))
            elif cmd == '/cancel':
                self.pending = None
                await self.send('ألغيت الموافقة المعلقة. هذا لا يوقف دفعة بدأت بالفعل.')
            elif cmd == '/status':
                await self.send(f'Elle Cleaner يعمل.\nالقناة: {self.channel_id}\nالحد لكل دفعة: {self.batch}\n'
                                f'عملية جارية: {"نعم" if self.lock.locked() else "لا"}\n'
                                f'موافقة معلقة: {"نعم" if self.valid_plan() else "لا"}')
        @self.client.on(events.CallbackQuery())
        async def callback(event):
            if event.sender_id != self.owner or event.chat_id != self.owner:
                await event.answer('غير مصرح', alert=True); return
            data = event.data.decode('ascii', errors='ignore')
            if not self.valid_plan() or data not in (f'yes:{self.pending.code}',f'no:{self.pending.code}'):
                await event.answer('انتهت الموافقة أو ألغيت.', alert=True); return
            if data.startswith('no:'):
                self.pending = None
                await event.answer('تم الإلغاء')
                await self.send('ألغيت الدفعة. لم يتم حذف أحد بسبب هذه الموافقة.')
            else:
                await event.answer('تم استلام الموافقة')
                await self.cleanup(data[4:])
        task = asyncio.create_task(self.daily())
        log.info('Bot started; owner=%s channel=%s', self.owner, self.channel_id)
        try:
            await self.client.run_until_disconnected()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

if __name__ == '__main__':
    asyncio.run(Cleaner().run())
