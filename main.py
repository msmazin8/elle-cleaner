"""Elle Cleaner V2 beta. Public registration and bans are opt-in."""
import asyncio
import logging
import os
import re
import secrets
import sqlite3
from pathlib import Path
from time import monotonic
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv
from telethon import TelegramClient, events, Button, functions, types, utils, errors
from rules import eligible, flags
from range_rules import parse_range, Approval, MAX_WIDTH, MAX_END

load_dotenv(Path(__file__).with_name('.env'))
DATA = Path(os.getenv('DATA_DIR') or '/data')
DATA.mkdir(parents=True, exist_ok=True)
logging.basicConfig(level=logging.INFO)
logging.getLogger('telethon').setLevel(logging.WARNING)
log = logging.getLogger('elle')

GUIDE_CAPTIONS = [
    "🤖 Meet Elle Cleaner V2.1\n\nبوت ذكي لاكتشاف الحسابات المحذوفة والمصنفة من Telegram كمزيفة أو احتيالية، ومراجعتها قبل التنظيف.\n\nDetect deleted accounts and accounts flagged as fake or scam by Telegram, then review before cleanup.\n\n🆓 مجاني | Free\n🔓 مفتوح المصدر | Open Source\n🌐 عربي وإنجليزي | Arabic & English\n\n💜 Elle Bots\nhttps://t.me/elle_msz8",
    "🔗 Step 01 | ربط القناة\n\nأضف البوت مشرفاً في قناتك مع صلاحية الحظر. افتح البوت واضغط /start ثم استخدم /add @channel لربط القناة.\n\nAdd the bot as an admin with ban permissions, start it and link your channel using /add @channel.\n\n💜 Elle Bots\nhttps://t.me/elle_msz8",
    "🔍 Step 02 | فحص الحسابات\n\nاستخدم /scan لاختيار 100 أو 250 أو 500 أو 1000 حساب متاح، أو /scan 501-1000 لنطاق مخصص. التغطية تعتمد على Telegram.\n\nChoose a scan size or a custom range. Coverage depends on Telegram. No bans during scanning.\n\n💜 Elle Bots\nhttps://t.me/elle_msz8",
    "🛡️ Step 03 | التنظيف الآمن\n\nاستخدم /review لمراجعة المرشحين، ثم أكد الحظر أو ألغِه. لا يوجد حظر تلقائي. /daily on للفحص اليومي الاختياري.\n\nReview candidates before confirming or cancelling bans. No automatic bans. Optional daily scans: /daily on.\n\n💜 Elle Bots\nhttps://t.me/elle_msz8"
]

class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS channels(
            uid INTEGER, cid INTEGER, raw_id INTEGER, access_hash INTEGER,
            PRIMARY KEY(uid,cid));
        CREATE TABLE IF NOT EXISTS selected(uid INTEGER PRIMARY KEY,cid INTEGER);
        CREATE TABLE IF NOT EXISTS blocked(uid INTEGER PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS onboarding(uid INTEGER PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS preferences(uid INTEGER PRIMARY KEY, lang TEXT NOT NULL DEFAULT 'ar', daily INTEGER NOT NULL DEFAULT 0);
        """)
    def add(self, uid, cid, peer):
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO channels VALUES(?,?,?,?)',
                            (uid,cid,peer.channel_id,peer.access_hash))
            self.db.execute('INSERT OR REPLACE INTO selected VALUES(?,?)',(uid,cid))
    def list(self,uid):
        return [r[0] for r in self.db.execute(
            'SELECT cid FROM channels WHERE uid=? ORDER BY cid',(uid,))]
    def select(self,uid,cid):
        if cid not in self.list(uid): return False
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO selected VALUES(?,?)',(uid,cid))
        return True
    def active(self,uid):
        r=self.db.execute('SELECT c.cid,c.raw_id,c.access_hash FROM channels c JOIN selected s ON c.uid=s.uid AND c.cid=s.cid WHERE c.uid=?',(uid,)).fetchone()
        if not r: raise ValueError('Add a channel first / أضف قناة أولاً: /add @channel')
        return r[0],types.InputPeerChannel(r[1],r[2])
    def remove(self,uid,cid):
        with self.db:
            self.db.execute('DELETE FROM channels WHERE uid=? AND cid=?',(uid,cid))
            self.db.execute('DELETE FROM selected WHERE uid=? AND cid=?',(uid,cid))
    def language(self,uid):
        r=self.db.execute('SELECT lang FROM preferences WHERE uid=?',(uid,)).fetchone()
        return r[0] if r else 'ar'
    def set_language(self,uid,lang):
        with self.db:
            self.db.execute('INSERT INTO preferences(uid,lang) VALUES(?,?) ON CONFLICT(uid) DO UPDATE SET lang=excluded.lang',(uid,lang))
    def daily(self,uid,enabled):
        with self.db:
            self.db.execute('INSERT INTO preferences(uid,daily) VALUES(?,?) ON CONFLICT(uid) DO UPDATE SET daily=excluded.daily',(uid,int(enabled)))
    def daily_users(self):
        return [r[0] for r in self.db.execute('SELECT uid FROM preferences WHERE daily=1 ORDER BY uid')]
    def onboarded(self,uid):
        return bool(self.db.execute('SELECT 1 FROM onboarding WHERE uid=?',(uid,)).fetchone())
    def mark_onboarded(self,uid):
        with self.db: self.db.execute('INSERT OR IGNORE INTO onboarding VALUES(?)',(uid,))
    def setting(self,key):
        r=self.db.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
        return r[0] if r else ''
    def set_setting(self,key,value):
        with self.db:
            self.db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,value))
    def stats(self):
        return self.db.execute('SELECT count(DISTINCT uid),count(DISTINCT cid) FROM channels').fetchone()
    def blocked(self,uid):
        return bool(self.db.execute('SELECT 1 FROM blocked WHERE uid=?',(uid,)).fetchone())
    def block(self,uid,enabled):
        with self.db:
            if enabled: self.db.execute('INSERT OR IGNORE INTO blocked VALUES(?)',(uid,))
            else: self.db.execute('DELETE FROM blocked WHERE uid=?',(uid,))

class Cleaner:
    def __init__(self):
        self.owner=int(os.environ['OWNER_ID'])
        self.token=os.environ['BOT_TOKEN']
        self.bot_id=int(self.token.split(':')[0])
        self.batch=max(1,min(25,int(os.getenv('MAX_PER_CLEANUP','25'))))
        self.trusted={int(s) for s in os.getenv('TRUSTED_IDS','').split(',') if s.strip()}
        self.client=TelegramClient(str(DATA/'bot_session'),int(os.environ['API_ID']),
                                   os.environ['API_HASH'],flood_sleep_threshold=0,request_retries=1)
        self.store=Store(DATA/'registrations.sqlite3')
        self.pending={}
        self.lock=asyncio.Lock()
        self.cooldown=0
        self.last_scan={}
        self.public=os.getenv('PUBLIC_BETA','0')=='1'
        self.allow_bans=os.getenv('ALLOW_BANS','0')=='1'
        self.required_channel=os.getenv('REQUIRED_CHANNEL','@elle_msz8').strip()
        self.join_url='https://t.me/elle_msz8'
        self.required_peer=None
        self.membership_ready=False
        self.publishing=False
        self.link_input={}

    def allowed(self,uid):
        return uid==self.owner or (self.public and not self.store.blocked(uid))
    def safe(self,uid):
        return {uid,self.owner,self.bot_id}|self.trusted
    def tr(self,uid,ar,en):
        return en if self.store.language(uid)=='en' else ar
    async def send(self,uid,msg,**kwargs):
        await self.client.send_message(uid,msg,parse_mode=None,**kwargs)
    async def prepare_membership(self):
        if not self.required_channel:
            self.membership_ready=True
            return True
        try:
            self.required_peer=await self.client.get_input_entity(self.required_channel)
            p=(await self.client(functions.channels.GetParticipantRequest(self.required_peer,types.InputPeerSelf()))).participant
            self.membership_ready=isinstance(p,(types.ChannelParticipantAdmin,types.ChannelParticipantCreator))
        except Exception as exc:
            self.membership_ready=False
            log.warning('Membership verification setup: %s',type(exc).__name__)
        return self.membership_ready
    async def membership(self,uid):
        if not self.required_channel or uid==self.owner: return True
        if not self.membership_ready and not await self.prepare_membership(): return None
        try:
            p=(await self.client(functions.channels.GetParticipantRequest(self.required_peer,await self.client.get_input_entity(uid)))).participant
            if isinstance(p,types.ChannelParticipantBanned):
                return not bool(p.left) and not bool(getattr(p.banned_rights,'view_messages',False))
            return isinstance(p,(types.ChannelParticipant,types.ChannelParticipantSelf,types.ChannelParticipantAdmin,types.ChannelParticipantCreator))
        except errors.UserNotParticipantError: return False
        except errors.FloodWaitError: raise
        except Exception as exc:
            self.membership_ready=False
            log.warning('Membership check unavailable: %s',type(exc).__name__)
            return None
    async def subscription_prompt(self,uid,status):
        message=self.tr(uid,'💜 أهلاً بك في Elle Bots!\nاشترك في قناتنا الرسمية لاستخدام خدمات البوت مجاناً، ثم اضغط تحقق الآن.','💜 Welcome to Elle Bots!\nJoin our official channel for free access, then tap Verify membership.')
        if status is None:
            message+=self.tr(uid,'\nتعذر التحقق حالياً؛ حاول مرة أخرى لاحقاً.','\nVerification is temporarily unavailable. Please try again.')
        await self.send(uid,message,buttons=[
            [Button.url(self.tr(uid,'📢 الاشتراك في Elle Bots','📢 Join Elle Bots'),self.join_url)],
            [Button.inline(self.tr(uid,'✅ اشتركت، تحقق الآن','✅ Joined, verify'),data='join:check')],
            [Button.inline('العربية / English',data='menu:lang')],
            [Button.inline(self.tr(uid,'📘 دليل الاستخدام','📘 User guide'),data='menu:guide')]])
    async def gate(self,uid,notify=True):
        status=await self.membership(uid)
        if status is True: return True
        self.pending.pop(uid,None)
        if notify: await self.subscription_prompt(uid,status)
        return False
    async def publish_guide_photo(self,uid,photo):
        if uid!=self.owner or not self.publishing: return
        ids=[int(i) for i in self.store.setting('publish_guide_ids').split(',') if i]
        if len(ids)>=4:
            self.publishing=False
            await self.send(uid,'تم نشر الدليل مسبقاً.')
            return
        channel=await self.client.get_input_entity('@elle_msz8')
        p=(await self.client(functions.channels.GetParticipantRequest(channel,types.InputPeerSelf()))).participant
        if not (isinstance(p,types.ChannelParticipantCreator) or (isinstance(p,types.ChannelParticipantAdmin) and getattr(p.admin_rights,'post_messages',False))):
            raise PermissionError('امنح البوت صلاحية نشر الرسائل في Elle Bots.')
        msg=await self.client.send_file(channel,photo,caption=GUIDE_CAPTIONS[len(ids)],parse_mode=None)
        ids.append(msg.id)
        self.store.set_setting('publish_guide_ids',','.join(map(str,ids)))
        log.info('Guide photo published: %s/4, message=%s',len(ids),msg.id)
        if len(ids)==4:
            self.store.set_setting('guide_ids',','.join(map(str,ids)))
            self.publishing=False
            await self.send(uid,'✅ تم نشر الصور الأربع في Elle Bots وربطها بدليل الاستخدام تلقائياً.\n'+'\n'.join(f'https://t.me/elle_msz8/{i}' for i in ids))
        else:
            await self.send(uid,f'✅ تم نشر الصورة {len(ids)}/4. أرسل الصورة التالية.')
    async def guide(self,uid):
        ids=self.store.setting('guide_ids')
        if ids and self.required_channel:
            try:
                await self.client.forward_messages(uid,[int(i) for i in ids.split(',')],from_peer=self.required_channel)
            except Exception as exc:
                log.warning('Guide forwarding unavailable: %s',type(exc).__name__)
        await self.send(uid,self.tr(uid,
            '📘 دليل Elle Cleaner\n1. أضف البوت مشرفاً بقناتك مع صلاحية الحظر.\n2. /add @channel لربطها.\n3. /scan أو /scan 501-1000 للفحص.\n4. /review لمراجعة المرشحين ثم تأكيد الحظر أو إلغائه.\nلا يوجد حظر تلقائي. الصور والشروحات في القناة الرسمية.',
            '📘 Elle Cleaner guide\n1. Add the bot as channel admin with ban permission.\n2. /add @channel to link.\n3. /scan or /scan 501-1000 to scan.\n4. /review then confirm or cancel bans.\nNo automatic bans. Illustrated guides are on our official channel.'),
            buttons=[[Button.url(self.tr(uid,'📚 الصور والشروحات','📚 Illustrated guides'),self.join_url)]])
    async def welcome(self,uid):
        if not self.store.onboarded(uid):
            await self.guide(uid)
            self.store.mark_onboarded(uid)
        await self.help(uid)
    def flood(self,exc):
        self.cooldown=max(self.cooldown,monotonic()+exc.seconds+2)
        return f'Telegram rate limit / حد الطلبات: {exc.seconds}s. Try later.'
    def check_cooldown(self):
        if monotonic()<self.cooldown: raise ValueError('Telegram cooldown active / حاول لاحقاً')
    async def authorize(self,uid,channel):
        if not self.allowed(uid): raise PermissionError('Access disabled')
        user=await self.client.get_input_entity(uid)
        p=(await self.client(functions.channels.GetParticipantRequest(channel,user))).participant
        if not (isinstance(p,types.ChannelParticipantCreator) or
                (isinstance(p,types.ChannelParticipantAdmin) and getattr(p.admin_rights,'ban_users',False))):
            raise PermissionError('You need channel admin ban permission / يلزم إذن الحظر')
        b=(await self.client(functions.channels.GetParticipantRequest(channel,types.InputPeerSelf()))).participant
        if not isinstance(b,types.ChannelParticipantAdmin) or not getattr(b.admin_rights,'ban_users',False):
            raise PermissionError('Bot needs admin ban permission / امنح البوت إذن الحظر')

    async def add(self,uid,ref):
        if not re.fullmatch(r'@[A-Za-z0-9_]{4,32}|-100\d{5,16}',ref):
            raise ValueError('Use /add @channel or /add -100… (cached private channel)')
        target=int(ref) if ref.startswith('-') else ref
        entity=await self.client.get_entity(target)
        if not isinstance(entity,types.Channel) or not (entity.broadcast or entity.megagroup) or getattr(entity,'gigagroup',False):
            raise ValueError(self.tr(uid,'يدعم البوت القنوات والمجموعات الفائقة (Supergroups). المجموعات القديمة غير مدعومة.','Supports broadcast channels and supergroups; legacy basic groups are unsupported.'))
        peer=utils.get_input_peer(entity)
        cid=utils.get_peer_id(entity)
        if self.required_peer and cid==utils.get_peer_id(self.required_peer):
            raise PermissionError('Official channel is protected / القناة الرسمية محمية')
        await self.authorize(uid,peer)
        if len(self.store.list(uid))>=10 and cid not in self.store.list(uid):
            raise ValueError('10 channels per user in beta')
        self.store.add(uid,cid,peer)
        self.pending.pop(uid,None)
        name=getattr(entity,'title',str(cid))
        kind=self.tr(uid,'مجموعة','Group') if entity.megagroup else self.tr(uid,'قناة','Channel')
        await self.send(uid,self.tr(uid,f'✅ تم الربط والتحقق بنجاح\n{kind}: {name}',f'✅ Linked and verified\n{kind}: {name}'),buttons=[[Button.inline(self.tr(uid,'🔎 بدء الفحص','🔎 Scan'),data='menu:scan')],[Button.inline(self.tr(uid,'📋 حساباتي المرتبطة','📋 My chats'),data='menu:chats')]])

    def prune(self):
        now=monotonic()
        for uid,p in list(self.pending.items()):
            if not p.valid(uid,p.channel): self.pending.pop(uid,None)
        for uid,stamp in list(self.last_scan.items()):
            if now-stamp>=30: self.last_scan.pop(uid,None)

    async def language_menu(self,uid):
        await self.send(uid,'اختر اللغة / Choose language',buttons=[[Button.inline('العربية',data='lang:ar'),Button.inline('English',data='lang:en')]])
    async def link_menu(self,uid,kind):
        self.link_input[uid]=(kind,monotonic()+300)
        await self.send(uid,self.tr(uid,'أضف البوت مشرفاً مع صلاحية الحظر، ثم أرسل @username أو رقم -100… للقناة أو المجموعة الفائقة.','Add the bot as an admin with ban permission, then send the @username or -100… ID of the channel or supergroup.'),buttons=[[Button.inline(self.tr(uid,'إلغاء','Cancel'),data='menu:cancel_link')]])
    async def chats_menu(self,uid):
        rows=[]
        for cid in self.store.list(uid):
            label=str(cid)
            try:
                ent=await self.client.get_entity(cid)
                label=('👥 ' if getattr(ent,'megagroup',False) else '📢 ')+getattr(ent,'title',label)
            except Exception: pass
            rows.append([Button.inline(label[:45],data=f'menu:use:{cid}')])
        rows.append([Button.inline(self.tr(uid,'➕ ربط قناة','➕ Add channel'),data='menu:add:channel'),Button.inline(self.tr(uid,'➕ ربط مجموعة','➕ Add group'),data='menu:add:group')])
        await self.send(uid,self.tr(uid,'📋 اختر قناة أو مجموعة مرتبطة','📋 Select a linked channel or group'),buttons=rows)
    async def help(self,uid):
        await self.send(uid,self.tr(uid,
            '🛡️ Elle Cleaner V2.2\n/add @channel إضافة قناة أو مجموعة\n/channels قنواتك ومجموعاتك\n/use -100… اختيار قناة\n/remove -100… إلغاء الربط\n/scan اختر النطاق\n/scan 501-1000 نطاق مخصص\n/review مراجعة\n/cancel إلغاء\n/status الحالة\n/language اللغة\n/daily on أو off للفحص اليومي الاختياري للقناة المحددة',
            '🛡️ Elle Cleaner V2.2\n/add @channel link a channel or supergroup\n/channels your chats\n/use -100… select a channel\n/remove -100… unlink\n/scan choose a range\n/scan 501-1000 custom range\n/review inspect candidates\n/cancel cancel approval\n/status status\n/language language\n/daily on or off for optional daily scan of selected channel'),
            buttons=[[Button.inline(self.tr(uid,'➕ إضافة قناة','➕ Add channel'),data='menu:add:channel'),Button.inline(self.tr(uid,'➕ إضافة مجموعة','➕ Add group'),data='menu:add:group')],[Button.inline(self.tr(uid,'📋 قنواتي ومجموعاتي','📋 My chats'),data='menu:chats'),Button.inline(self.tr(uid,'🔎 فحص','🔎 Scan'),data='menu:scan')],[Button.inline(self.tr(uid,'🌐 اللغة','🌐 Language'),data='menu:lang'),Button.inline(self.tr(uid,'📘 دليل الاستخدام','📘 User guide'),data='menu:guide')],[Button.url('💬 '+self.tr(uid,'الدعم الفني','Support'),'https://t.me/ElleConnectBot'),Button.url('Elle Bots',self.join_url)]])
    async def daily_loop(self):
        tz=timezone(timedelta(hours=3))
        while True:
            now=datetime.now(tz)
            due=now.replace(hour=9,minute=0,second=0,microsecond=0)
            if due<=now: due+=timedelta(days=1)
            await asyncio.sleep((due-now).total_seconds())
            for uid in self.store.daily_users():
                if not self.allowed(uid): continue
                try:
                    async with self.lock:
                        self.prune()
                        if self.pending.get(uid): continue
                        if not await self.gate(uid,notify=False): continue
                        await asyncio.wait_for(self.scan(uid,(1,100)),timeout=180)
                except errors.FloodWaitError as exc:
                    self.pending.pop(uid,None)
                    self.flood(exc)
                    break
                except Exception as exc:
                    self.pending.pop(uid,None)
                    log.warning('Daily scan failed: %s',type(exc).__name__)
    async def scan_menu(self,uid):
        cid,ch=self.store.active(uid)
        await self.authorize(uid,ch)
        buttons=[[Button.inline(str(n),data=f'scan:{cid}:1-{n}') for n in (100,250)],
                 [Button.inline(str(n),data=f'scan:{cid}:1-{n}') for n in (500,1000)]]
        await self.send(uid,self.tr(uid,f'🔎 القناة: {cid}\nاختر النطاق أو اكتب /scan 501-1000',f'🔎 Channel: {cid}\nChoose a range or type /scan 501-1000'),buttons=buttons)

    async def scan(self,uid,bounds):
        self.check_cooldown()
        if monotonic()-self.last_scan.get(uid,-1e12)<30:
            raise ValueError('Wait 30s between scans / انتظر 30 ثانية')
        self.pending.pop(uid,None)
        cid,ch=self.store.active(uid)
        await self.authorize(uid,ch)
        a,b=bounds
        self.last_scan[uid]=monotonic()
        full=await self.client(functions.channels.GetFullChannelRequest(ch))
        expected=getattr(full.full_chat,'participants_count',None)
        seen=set(); candidates=[]; scanned=protected=unavailable=0
        async for user in self.client.iter_participants(ch,limit=b):
            if user.id in seen: continue
            seen.add(user.id)
            pos=len(seen)
            if pos<a: continue
            if pos>b: break
            scanned+=1
            role=type(getattr(user,'participant',None)).__name__
            if user.id in self.safe(uid) or role in ('ChannelParticipantAdmin','ChannelParticipantCreator'):
                protected+=1; continue
            if eligible(user,role,self.safe(uid)):
                try:
                    peer=utils.get_input_peer(user)
                    if not isinstance(peer,types.InputPeerUser): raise ValueError()
                    candidates.append((user.id,peer,flags(user)))
                except (TypeError,ValueError): unavailable+=1
        subset=candidates[:self.batch]
        counts={f:sum(f in c[2] for c in candidates) for f in ('Deleted','Fake','Scam')}
        total=expected if expected is not None else "?"
        report=self.tr(uid,
            f'🔎 Elle Cleaner V2 • تقرير الفحص\nالقناة: {cid}\nالنطاق: {a}-{b}\n'
            f'إجمالي معلن: {total}\nالمفحوصون: {scanned}/{b-a+1}\nمحميون: {protected}\n'
            f'مرشحون: {len(candidates)}\nDeleted: {counts["Deleted"]} | Fake: {counts["Fake"]} | Scam: {counts["Scam"]}\n'
            f'معرفات غير قابلة للاستخدام: {unavailable}\nترتيب Telegram قد يتغير والتغطية غير مضمونة. لم يحظر أي حساب.',
            f'🔎 Elle Cleaner V2 • Scan\nChannel: {cid}\nRange: {a}-{b}\n'
            f'Advertised members: {total}\nChecked: {scanned}/{b-a+1}\nProtected: {protected}\n'
            f'Candidates: {len(candidates)}\nDeleted: {counts["Deleted"]} | Fake: {counts["Fake"]} | Scam: {counts["Scam"]}\n'
            f'Unusable peers: {unavailable}\nTelegram order may change; coverage not guaranteed. No accounts banned.')
        if subset:
            code=secrets.token_hex(12)
            self.pending[uid]=Approval(uid,cid,code,monotonic()+7200,subset,bounds)
            report+=self.tr(uid,f'\nالدفعة: {len(subset)}. /review\nالموافقة تنتهي بعد ساعتين.',f'\nBatch: {len(subset)}. /review\nApproval expires after 2h.')
            if self.allow_bans:
                report+=self.tr(uid,'\nالموافقة تحظر الحسابات من هذه القناة حتى رفع الحظر.','\nConfirming bans these accounts from this channel until unbanned.')
                yes=Button.inline(self.tr(uid,'تأكيد الحظر','Confirm ban'),data='yes:'+code)
                buttons=[[yes,Button.inline(self.tr(uid,'إلغاء','Cancel'),data='no:'+code)]]
            else:
                report+='\nPreview only / فحص تجريبي، الحظر معطل.'
                buttons=[[Button.inline(self.tr(uid,'إلغاء','Cancel'),data='no:'+code)]]
            await self.send(uid,report,buttons=buttons)
        else: await self.send(uid,report)

    async def cleanup(self,uid,code):
        if not self.allow_bans: raise PermissionError('Bans disabled in beta')
        if not await self.gate(uid): return
        self.check_cooldown()
        cid,ch=self.store.active(uid)
        p=self.pending.get(uid)
        if not p or not p.valid(uid,cid,code): raise ValueError('Expired or mismatched approval')
        self.pending.pop(uid,None)
        await self.authorize(uid,ch)
        ok=skip=fail=0
        stop=''
        for target,peer,_ in p.candidates:
            try:
                await self.authorize(uid,ch)
                if target in self.safe(uid): skip+=1; continue
                r=await self.client(functions.channels.GetParticipantRequest(ch,peer))
                user=next((u for u in r.users if u.id==target),None)
                if not eligible(user,type(r.participant).__name__,self.safe(uid)):
                    skip+=1; continue
                await self.client(functions.channels.EditBannedRequest(ch,peer,
                    types.ChatBannedRights(until_date=None,view_messages=True)))
                ok+=1
            except errors.UserNotParticipantError: skip+=1
            except errors.FloodWaitError as exc: fail+=1; stop=self.flood(exc); break
            except Exception as exc: fail+=1; stop=type(exc).__name__; break
            await asyncio.sleep(1.5)
        await self.send(uid,f'📋 Channel {cid}\nRange: {p.bounds[0]}-{p.bounds[1]}\n'
            f'Banned: {ok}\nSkipped: {skip}\nFailed/uncertain: {fail}\n'
            f'Not attempted: {len(p.candidates)-ok-skip-fail}\n{stop}')

    async def run(self):
        await self.client.start(bot_token=self.token)
        me=await self.client.get_me()
        if not me.bot or me.id!=self.bot_id: raise RuntimeError('Session identity mismatch')
        await self.prepare_membership()
        log.info('Required channel verification ready=%s',self.membership_ready)
        @self.client.on(events.NewMessage(incoming=True))
        async def on_message(event):
            uid=event.sender_id
            if not event.is_private or not uid or uid<=0 or not self.allowed(uid): return
            if uid==self.owner and self.publishing and event.photo:
                async with self.lock:
                    try:
                        await self.publish_guide_photo(uid,event.photo)
                    except Exception as exc:
                        self.publishing=False
                        log.warning('Guide publishing stopped: %s',type(exc).__name__)
                        await self.send(uid,'تعذر النشر؛ راجع صلاحيات البوت والمنشورات بالقناة قبل إعادة /publishguide.')
                return
            parts=(event.raw_text or '').strip().split(maxsplit=1)
            if not parts: return
            if uid in self.link_input:
                kind,expiry=self.link_input.pop(uid)
                raw=(event.raw_text or '').strip()
                if not raw.startswith('/'):
                    if monotonic()>expiry: return await self.send(uid,self.tr(uid,'انتهت مهلة الربط، اختر إضافة مجدداً.','Link request expired; choose Add again.'))
                    if self.lock.locked(): return await self.send(uid,'Busy / حاول لاحقاً')
                    async with self.lock:
                        try:
                            if await self.gate(uid): await self.add(uid,raw)
                        except Exception as exc:
                            await self.send(uid,str(exc) if isinstance(exc,(ValueError,PermissionError)) else self.tr(uid,'تعذر الربط، تحقق من الصلاحيات والمعرّف.','Link failed; check permissions and chat ID.'))
                    return
            cmd=parts[0].split('@')[0].lower(); arg=parts[1].strip() if len(parts)>1 else ''
            if cmd not in ('/start','/help','/add','/channels','/use','/remove','/scan','/review','/cancel','/status','/admin','/block','/unblock','/language','/daily','/guide','/setguide','/publishguide'): return
            if self.lock.locked(): return await self.send(uid,'Busy / عملية جارية، حاول لاحقاً')
            async with self.lock:
                self.prune()
                try:
                    if cmd not in ('/help','/guide','/language','/cancel','/remove','/setguide') and not (cmd=='/daily' and arg=='off'):
                        if not await self.gate(uid): return
                    if cmd=='/start':
                        if not self.store.onboarded(uid): await self.language_menu(uid)
                        else: await self.help(uid)
                    elif cmd=='/help': await self.help(uid)
                    elif cmd=='/guide': await self.guide(uid)
                    elif cmd=='/publishguide':
                        if uid!=self.owner: raise PermissionError('Unauthorized')
                        ids=[i for i in self.store.setting('publish_guide_ids').split(',') if i]
                        if arg=='cancel':
                            self.publishing=False
                            await self.send(uid,'تم إيقاف النشر.')
                        elif len(ids)>=4:
                            await self.send(uid,'تم نشر الدليل بالفعل.')
                        else:
                            self.publishing=True
                            await self.send(uid,f'أرسل الصورة رقم {len(ids)+1} من 4 كصورة عادية. سيتم نشرها مباشرة في Elle Bots مع الوصف الجاهز. أرسل الصور واحدة تلو الأخرى بعد تأكيد البوت.')
                    elif cmd=='/setguide':
                        if uid!=self.owner: raise PermissionError('Unauthorized')
                        refs=arg.split()
                        ids=[re.fullmatch(r'https://t\.me/elle_msz8/(\d+)',ref) for ref in refs]
                        if arg=='off': self.store.set_setting('guide_ids','')
                        elif not 1<=len(ids)<=4 or not all(ids): raise ValueError('Use /setguide followed by 1-4 official post links, or off')
                        else: self.store.set_setting('guide_ids',','.join(dict.fromkeys(m.group(1) for m in ids)))
                        await self.send(uid,'Guide updated / تم تحديث الدليل')
                    elif cmd=='/language':
                        await self.language_menu(uid)
                    elif cmd=='/daily':
                        if arg not in ('on','off'): raise ValueError('Use /daily on or /daily off')
                        if arg=='on':
                            self.check_cooldown()
                            cid,ch=self.store.active(uid)
                            await self.authorize(uid,ch)
                        self.store.daily(uid,arg=='on')
                        await self.send(uid,self.tr(uid,'تم ضبط الفحص اليومي الساعة 9 صباحاً بتوقيت اليمن، أول 100 حساب متاح، للقناة المحددة. لا حظر تلقائي.','Daily scan preference saved: 09:00 Yemen time, first 100 accessible members of selected channel. No automatic ban.') if arg=='on' else self.tr(uid,'تم إيقاف الفحص اليومي.','Daily scanning disabled.'))
                    elif cmd=='/admin':
                        if uid==self.owner:
                            n,c=self.store.stats()
                            await self.send(uid,f'Users: {n}\nChannels: {c}\nPublic beta: {self.public}\nBans enabled: {self.allow_bans}')
                    elif cmd in ('/block','/unblock'):
                        if uid!=self.owner: raise PermissionError('Unauthorized')
                        target=int(arg)
                        if target<=0 or target in (self.owner,self.bot_id): raise ValueError('Invalid user')
                        self.store.block(target,cmd=='/block')
                        self.pending.pop(target,None)
                        await self.send(uid,'Updated / تم التحديث')
                    elif cmd=='/channels': await self.chats_menu(uid)
                    elif cmd=='/use':
                        if not self.store.select(uid,int(arg)): raise ValueError('Channel not linked')
                        self.pending.pop(uid,None); await self.send(uid,'Selected / تم الاختيار')
                    elif cmd=='/remove':
                        self.store.remove(uid,int(arg)); self.pending.pop(uid,None); await self.send(uid,'Unlinked / تم إلغاء الربط')
                    elif cmd=='/cancel': self.pending.pop(uid,None); await self.send(uid,'Cancelled / تم الإلغاء')
                    elif cmd=='/status':
                        self.check_cooldown()
                        cid,ch=self.store.active(uid); await self.authorize(uid,ch)
                        await self.send(uid,f'Active / يعمل: {cid}\nApproval batch: {self.batch}\nPending: {uid in self.pending}\nBans enabled: {self.allow_bans}')
                    else:
                        self.check_cooldown()
                        if cmd=='/add': await self.add(uid,arg)
                        elif cmd=='/scan':
                            if arg: await asyncio.wait_for(self.scan(uid,parse_range(arg)),timeout=180)
                            else: await self.scan_menu(uid)
                        else:
                            cid,ch=self.store.active(uid); await self.authorize(uid,ch)
                            p=self.pending.get(uid)
                            if not p or not p.valid(uid,cid): raise ValueError('No valid approval')
                            await self.send(uid,f'Channel {cid} • {p.bounds}\n'+'\n'.join(f'{c[0]}: {", ".join(c[2])}' for c in p.candidates))
                except errors.FloodWaitError as exc:
                    self.pending.pop(uid,None); await self.send(uid,self.flood(exc))
                except (ValueError,PermissionError) as exc: await self.send(uid,str(exc))
                except Exception as exc:
                    self.pending.pop(uid,None); log.warning('Command failed: %s',type(exc).__name__)
                    await self.send(uid,f'Failed / تعذر التنفيذ: {type(exc).__name__}')
        @self.client.on(events.CallbackQuery())
        async def on_callback(event):
            uid=event.sender_id
            if not uid or uid!=event.chat_id or not self.allowed(uid):
                return await event.answer('Unauthorized',alert=True)
            if self.lock.locked(): return await event.answer('Busy',alert=True)
            async with self.lock:
                self.prune()
                try:
                    data=event.data.decode('ascii')
                    if data=='join:check':
                        await event.answer()
                        if await self.gate(uid):
                            try: await event.edit(self.tr(uid,'✅ تم التحقق من الاشتراك بنجاح.','✅ Subscription verified successfully.'),buttons=None)
                            except Exception: pass
                            if not self.store.onboarded(uid): await self.language_menu(uid)
                            else: await self.help(uid)
                        return
                    if data=='menu:guide':
                        await event.answer()
                        await self.guide(uid)
                        return
                    if data=='menu:lang':
                        await event.answer()
                        await self.language_menu(uid)
                        return
                    if data in ('lang:ar','lang:en'):
                        self.store.set_language(uid,data.split(':')[1])
                        await event.answer('✓')
                        if await self.gate(uid): await self.welcome(uid)
                        return
                    if not data.startswith('no:') and not await self.gate(uid):
                        await event.answer('Membership required')
                        return
                    if data=='menu:cancel_link':
                        self.link_input.pop(uid,None)
                        await event.answer('✓')
                        await self.help(uid)
                        return
                    if data in ('menu:add:channel','menu:add:group'):
                        await event.answer()
                        await self.link_menu(uid,data.rsplit(':',1)[1])
                        return
                    if data=='menu:chats':
                        await event.answer()
                        await self.chats_menu(uid)
                        return
                    if data.startswith('menu:use:'):
                        cid=int(data.rsplit(':',1)[1])
                        if cid not in self.store.list(uid): raise ValueError('Chat not linked')
                        self.store.select(uid,cid)
                        self.pending.pop(uid,None)
                        _,ch=self.store.active(uid)
                        await self.authorize(uid,ch)
                        await event.answer('✓')
                        await self.send(uid,self.tr(uid,'✅ تم الاختيار والتحقق بنجاح','✅ Selected and verified'),buttons=[[Button.inline(self.tr(uid,'🔎 فحص','🔎 Scan'),data='menu:scan')]])
                        return
                    if data=='menu:scan':
                        await event.answer()
                        await self.scan_menu(uid)
                        return
                    if data.startswith('scan:'):
                        _,cid,bounds=data.split(':',2)
                        if self.store.active(uid)[0]!=int(cid): raise ValueError('Channel changed')
                        await event.answer('Scan started')
                        await asyncio.wait_for(self.scan(uid,parse_range(bounds)),timeout=180)
                        return
                    action,code=data.split(':',1)
                    cid,ch=self.store.active(uid); p=self.pending.get(uid)
                    if action not in ('yes','no') or not p or not p.valid(uid,cid,code):
                        raise ValueError('Invalid approval')
                    if action=='no': self.pending.pop(uid,None); return await event.answer('Cancelled')
                    if not self.allow_bans: raise PermissionError('Bans disabled')
                    self.check_cooldown()
                    await event.answer('Approval received')
                    await self.cleanup(uid,code)
                except errors.FloodWaitError as exc: self.pending.pop(uid,None); await self.send(uid,self.flood(exc))
                except Exception as exc:
                    self.pending.pop(uid,None)
                    await self.send(uid,f'Not completed / لم يكتمل: {type(exc).__name__}')
        log.info('Elle Cleaner V2.2 channels and supergroups started; public=%s bans=%s',self.public,self.allow_bans)
        task=asyncio.create_task(self.daily_loop())
        try:
            await self.client.run_until_disconnected()
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)

if __name__=='__main__': asyncio.run(Cleaner().run())
