"""Elle Guardian: owner-authorized security monitoring and opt-in leaver bans."""
import asyncio
import json
import logging
import os
import re
import sqlite3
import time
import urllib.request
import urllib.error
from pathlib import Path
from urllib.parse import urlsplit
from dashboard import Dashboard

class BucketStorage:
    """Private single-writer SQLite snapshots; no message content is stored."""
    KEY='elle-guardian/v1/guardian.sqlite3'
    def __init__(self):
        import boto3
        from botocore.config import Config
        self.bucket=os.environ['GUARDIAN_S3_BUCKET']
        self.client=boto3.client('s3',endpoint_url=os.environ['GUARDIAN_S3_ENDPOINT'],
            region_name=os.getenv('GUARDIAN_S3_REGION','auto'),
            config=Config(s3={'addressing_style':('virtual' if os.getenv('GUARDIAN_S3_STYLE','virtual-host')=='virtual-host' else 'path')},
                connect_timeout=8,read_timeout=15,retries={'max_attempts':2}))
    def restore(self,path):
        from botocore.exceptions import ClientError
        tmp=path.with_suffix('.restore')
        try:
            self.client.download_file(self.bucket,self.KEY,str(tmp))
        except ClientError as exc:
            if exc.response.get('Error',{}).get('Code') in ('404','NoSuchKey','NotFound'):
                if path.exists():
                    raise RuntimeError('Unexpected local database with missing remote snapshot')
                return
            raise
        with sqlite3.connect(tmp) as check:
            if check.execute('PRAGMA quick_check').fetchone()[0]!='ok':
                raise RuntimeError('Invalid database snapshot')
        tmp.replace(path)
    def save(self,store,path):
        tmp=path.with_suffix('.snapshot')
        try:
            with sqlite3.connect(tmp) as dest:
                store.db.backup(dest)
            self.client.upload_file(str(tmp),self.bucket,self.KEY)
        finally:
            tmp.unlink(missing_ok=True)

class APIError(Exception):
    def __init__(self,message,retry_after=0):
        super().__init__(message)
        self.retry_after=retry_after

class API:
    def __init__(self,token):
        self.url='https://api.telegram.org/bot'+token+'/'
    def call(self,method,**params):
        req=urllib.request.Request(self.url+method,data=json.dumps(params).encode(),headers={'Content-Type':'application/json'})
        try:
            with urllib.request.urlopen(req,timeout=45) as r: result=json.load(r)
        except urllib.error.HTTPError as e:
            delay=0
            if e.code==429:
                try:delay=int(json.load(e).get('parameters',{}).get('retry_after',60))
                except (ValueError,TypeError,OSError):delay=60
            raise APIError('Telegram HTTP '+str(e.code),delay) from None
        except (urllib.error.URLError,TimeoutError,OSError):
            raise APIError('Telegram network unavailable') from None
        if not result.get('ok'): raise APIError('Telegram rejected request')
        return result['result']
    def send(self,uid,text,**kwargs):
        return self.call('sendMessage',chat_id=uid,text=text,**kwargs)
    def copy(self,target,source,mid):
        return self.call('copyMessage',chat_id=target,from_chat_id=source,message_id=mid)


ADMIN={'creator','administrator'}
SUPPORTED_CHATS={'channel','supergroup','group'}
RIGHTS=('can_change_info','can_delete_messages','can_edit_messages','can_post_messages','can_promote_members','can_invite_users','can_restrict_members','can_manage_chat','can_post_stories','can_edit_stories','can_delete_stories','is_anonymous')
def admin_signature(member):
    return (member.get('status'),tuple(k for k in RIGHTS if member.get(k) is True))
def admin_change(old,new):
    if old.get('status') not in ADMIN and new.get('status') not in ADMIN: return False
    return admin_signature(old)!=admin_signature(new)
def domain(url):
    try:
        s=urlsplit(url if '://' in url else 'https://'+url)
        if s.scheme.lower() not in ('http','https'): return None
        return s.hostname.lower().rstrip('.') if s.hostname else None
    except (ValueError,AttributeError): return None
def post_domains(msg):
    text=msg.get('text') or msg.get('caption') or ''
    entities=msg.get('entities') or msg.get('caption_entities') or []
    raw=text.encode('utf-16-le')
    urls=[]
    for e in entities:
        if e.get('type')=='text_link': urls.append(e.get('url',''))
        elif e.get('type')=='url':
            i=e['offset']*2; j=i+e['length']*2
            urls.append(raw[i:j].decode('utf-16-le',errors='replace'))
    return sorted({d for u in urls if (d:=domain(u))})
def unapproved(domains,allowed):
    return [d for d in domains if not any(d==a or d.endswith('.'+a) for a in allowed)]
class Store:
    def __init__(self,path):
        self.db=sqlite3.connect(path)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS channels(cid INTEGER PRIMARY KEY,uid INTEGER NOT NULL,title TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1,links INTEGER NOT NULL DEFAULT 0,posts INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS domains(cid INTEGER NOT NULL,domain TEXT NOT NULL,PRIMARY KEY(cid,domain));
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS leaver_modes(cid INTEGER PRIMARY KEY,mode TEXT NOT NULL,since INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS departures(cid INTEGER,uid INTEGER,event_at INTEGER NOT NULL,state TEXT NOT NULL,PRIMARY KEY(cid,uid));
        CREATE TABLE IF NOT EXISTS notification_routes(cid INTEGER PRIMARY KEY,mode TEXT NOT NULL,target INTEGER);
        """)
    def channel(self,cid):
        return self.db.execute('SELECT cid,uid,title,active,links,posts FROM channels WHERE cid=?',(cid,)).fetchone()
    def register(self,cid,uid,title):
        old=self.channel(cid)
        with self.db:
            if old and old[1]!=uid:
                self.db.execute('DELETE FROM channels WHERE cid=?',(cid,))
                self.db.execute('DELETE FROM domains WHERE cid=?',(cid,))
                self.db.execute('DELETE FROM leaver_modes WHERE cid=?',(cid,))
                self.db.execute('DELETE FROM departures WHERE cid=?',(cid,))
                self.db.execute('DELETE FROM notification_routes WHERE cid=?',(cid,))
            self.db.execute('INSERT INTO channels(cid,uid,title) VALUES(?,?,?) ON CONFLICT(cid) DO UPDATE SET title=excluded.title,active=1',(cid,uid,title))
    def channels(self,uid):
        return self.db.execute('SELECT cid,title,active FROM channels WHERE uid=? ORDER BY cid',(uid,)).fetchall()
    def disable(self,cid):
        with self.db:
            self.db.execute('UPDATE channels SET active=0 WHERE cid=?',(cid,))
            self.db.execute('DELETE FROM leaver_modes WHERE cid=?',(cid,))
            self.db.execute("UPDATE departures SET state='cancelled' WHERE cid=? AND state='pending'",(cid,))
    def mode(self,cid,key,on):
        if key not in ('links','posts'): raise ValueError('mode')
        with self.db: self.db.execute(f'UPDATE channels SET {key}=? WHERE cid=?',(int(on),cid))
    def allow(self,cid,d,enabled):
        with self.db:
            if enabled: self.db.execute('INSERT OR IGNORE INTO domains VALUES(?,?)',(cid,d))
            else: self.db.execute('DELETE FROM domains WHERE cid=? AND domain=?',(cid,d))
    def domains(self,cid):
        return [r[0] for r in self.db.execute('SELECT domain FROM domains WHERE cid=? ORDER BY domain',(cid,))]
    def leaver_mode(self,cid):
        return self.db.execute('SELECT mode,since FROM leaver_modes WHERE cid=?',(cid,)).fetchone() or ('off',0)
    def set_leaver_mode(self,cid,mode):
        if mode not in ('off','manual','auto'): raise ValueError('mode')
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO leaver_modes VALUES(?,?,?)',(cid,mode,int(time.time())))
            self.db.execute("UPDATE departures SET state='cancelled' WHERE cid=? AND state='pending'",(cid,))
    def departure(self,cid,uid):
        return self.db.execute('SELECT event_at,state FROM departures WHERE cid=? AND uid=?',(cid,uid)).fetchone()
    def record_departure(self,cid,uid,stamp):
        existing=self.departure(cid,uid)
        if existing and existing[0]>=stamp: return False
        with self.db: self.db.execute("INSERT OR REPLACE INTO departures VALUES(?,?,?,'pending')",(cid,uid,stamp))
        return True
    def departure_state(self,cid,uid,state):
        with self.db: self.db.execute('UPDATE departures SET state=? WHERE cid=? AND uid=?',(state,cid,uid))
    def recorded_bans(self,cid):
        return self.db.execute("SELECT uid,event_at,state FROM departures WHERE cid=? AND state IN ('banned','attempted') ORDER BY event_at DESC,uid",(cid,)).fetchall()
    def pending_departures(self,cid):
        return self.db.execute("SELECT uid,event_at FROM departures WHERE cid=? AND state='pending' AND event_at>=? ORDER BY event_at DESC LIMIT 25",(cid,int(time.time())-86400)).fetchall()
    def set_setting_kind(self,cid,kind):
        with self.db: self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(f'kind:{cid}',kind))
    def kind(self,cid):
        r=self.db.execute('SELECT value FROM settings WHERE key=?',(f'kind:{cid}',)).fetchone()
        return r[0] if r else 'channel'
    def notification_route(self,cid):
        return self.db.execute('SELECT mode,target FROM notification_routes WHERE cid=?',(cid,)).fetchone() or ('private',None)
    def set_notification_route(self,cid,mode,target=None):
        if mode not in ('private','public','both') or (mode!='private' and not isinstance(target,int)):
            raise ValueError('notification route')
        with self.db: self.db.execute('INSERT OR REPLACE INTO notification_routes VALUES(?,?,?)',(cid,mode,target if mode!='private' else None))
    def offset(self):
        r=self.db.execute("SELECT value FROM settings WHERE key='offset'").fetchone()
        return int(r[0]) if r else 0
    def save_offset(self,n):
        with self.db: self.db.execute("INSERT OR REPLACE INTO settings VALUES('offset',?)",(str(n),))
class Guardian:
    def __init__(self,api,store,bot_id):
        self.api,self.store,self.bot_id=api,store,bot_id
        self.ui=Dashboard(self)
        self.unban_jobs={}
        self.mt_session=''
        self.live_peers={}
        self.live_channels={}
    def subscribed(self,uid):
        try:
            official=os.getenv('REQUIRED_CHANNEL_ID','@elle_msz8')
            chat=int(official) if official.lstrip('-').isdigit() else official
            admin=self.api.call('getChatMember',chat_id=chat,user_id=self.bot_id)
            if admin.get('status') not in ('administrator','creator'): return False
            member=self.api.call('getChatMember',chat_id=chat,user_id=uid)
            return member.get('status') in ('member','administrator','creator') or (member.get('status')=='restricted' and member.get('is_member') is True)
        except APIError:
            return False
    def owner(self,cid,uid):
        return self.api.call('getChatMember',chat_id=cid,user_id=uid).get('status')=='creator'
    def bot_admin(self,cid):
        return self.api.call('getChatMember',chat_id=cid,user_id=self.bot_id).get('status')=='administrator'
    def authorized(self,cid,uid):
        r=self.store.channel(cid)
        return bool(r and r[1]==uid and r[3] and self.bot_admin(cid) and self.owner(cid,uid))
    def public_target(self,cid,uid,target):
        # Destination is either the protected channel or its current linked discussion group.
        if not self.authorized(cid,uid): return False
        if target==cid:
            p=self.api.call('getChatMember',chat_id=cid,user_id=self.bot_id)
            ch=self.api.call('getChat',chat_id=cid)
            return p.get('status')=='administrator' and (ch.get('type') in ('group','supergroup') or (ch.get('type')=='channel' and p.get('can_post_messages') is True))
        ch=self.api.call('getChat',chat_id=cid)
        if ch.get('linked_chat_id')!=target: return False
        group=self.api.call('getChat',chat_id=target)
        if group.get('type')!='supergroup': return False
        user=self.api.call('getChatMember',chat_id=target,user_id=uid)
        bot=self.api.call('getChatMember',chat_id=target,user_id=self.bot_id)
        return user.get('status') in ('creator','administrator') and bot.get('status')=='administrator'
    def notify(self,r,text,public=None,keyboard=None):
        if not r or not r[3]: return
        cid,uid,title,*_=r
        if not self.bot_admin(cid) or not self.owner(cid,uid):
            self.store.disable(cid)
            return
        if not self.subscribed(uid): return
        mode,target=self.store.notification_route(cid)
        if mode in ('private','both'):
            try:
                kw={'link_preview_options':{'is_disabled':True}}
                if keyboard:kw['reply_markup']={'inline_keyboard':keyboard}
                self.api.send(uid,'🛡️ Elle Guardian\n'+title+'\n\n'+text,**kw)
            except APIError: logging.warning('Private notification unavailable')
        if public and mode in ('public','both'):
            try:
                if self.public_target(cid,uid,target):
                    self.api.send(target,'🛡️ Elle Guardian\n\n'+public,link_preview_options={'is_disabled':True})
                else: logging.warning('Public notification destination no longer authorized')
            except APIError: logging.warning('Public notification unavailable')
    def departure_message(self,uid,result):
        t=lambda ar,en:self.ui.tr(uid,ar,en)
        messages={
            'banned':t('✅ تم حظر عضو غادر القناة طوعاً، ولن يتمكن من العودة حتى رفع الحظر.','✅ A member who left voluntarily has been banned. They cannot rejoin until unbanned.'),
            'ignored':t('✅ تم تجاهل المغادرة دون حظر.','✅ Departure ignored. No ban applied.'),
            'permissions':t('⚠️ تعذر الحظر: تحقق من صلاحيات البوت.','⚠️ Ban unavailable: check bot permissions.'),
            'uncertain':t('⚠️ تعذر تأكيد نتيجة الحظر. راجع قائمة الحالات المسجلة.','⚠️ Ban result could not be verified. Review recorded cases.'),
            'skipped':t('ℹ️ لم يُنفذ الحظر لأن حالة العضوية تغيرت.','ℹ️ No ban applied because membership changed.'),
            'no_pending':t('ℹ️ لا يوجد طلب صالح للحظر.','ℹ️ No valid pending ban request.'),
            'protected':t('ℹ️ الحساب مستثنى من الحظر.','ℹ️ Account is exempt from bans.')}
        return messages.get(result,t('تعذر تنفيذ الطلب.','Request could not be completed.'))
    def can_ban(self,cid):
        p=self.api.call('getChatMember',chat_id=cid,user_id=self.bot_id)
        return p.get('status')=='administrator' and p.get('can_restrict_members') is True
    def live_bans(self,cid,uid):
        """Read Telegram's kicked list, not the local departure history."""
        if not self.authorized(cid,uid) or not self.can_ban(cid) or self.store.kind(cid)=='group':
            raise APIError('Unauthorized or unsupported chat')
        try:
            chat=self.api.call('getChat',chat_id=cid)
            if chat.get('type') not in ('channel','supergroup'): raise APIError('Unsupported chat')
            return asyncio.run(asyncio.wait_for(self.fetch_live_bans(cid,chat.get('username')),timeout=90))
        except Exception as exc:
            logging.warning('Live ban list unavailable: %s',type(exc).__name__)
            raise APIError('Live ban list unavailable') from None
    async def fetch_live_bans(self,cid,username):
        from telethon import TelegramClient,functions,types,utils
        from telethon.sessions import StringSession
        session=StringSession(self.mt_session)
        client=TelegramClient(session,int(os.environ['API_ID']),os.environ['API_HASH'],receive_updates=False,flood_sleep_threshold=0,request_retries=1,connection_retries=1)
        try:
            await client.start(bot_token=os.environ['GUARDIAN_BOT_TOKEN'])
            me=await client.get_me()
            if not me.bot or me.id!=self.bot_id:raise APIError('Identity mismatch')
            self.mt_session=session.save()
            raw,kind=utils.resolve_id(cid)
            if kind is not types.PeerChannel:raise APIError('Unsupported chat')
            if username:
                peer=await client.get_input_entity('@'+username)
                if utils.get_peer_id(peer)!=cid:raise APIError('Chat identity mismatch')
            else:
                # Telegram specifies zero access hashes for bots without a cached hash.
                peer=types.InputPeerChannel(raw,0)
            result=set(); offset=0; total=None
            peer_map={}
            while True:
                page=await client(functions.channels.GetParticipantsRequest(peer,types.ChannelParticipantsKicked(''),offset,200,0))
                total=page.count
                participants=page.participants
                if not participants:break
                entities={utils.get_peer_id(e):e for e in [*page.users,*page.chats] if isinstance(e,(types.User,types.Channel,types.ChannelForbidden))}
                previous=len(result)
                for p in participants:
                    if not isinstance(p,types.ChannelParticipantBanned) or not getattr(p.banned_rights,'view_messages',False):continue
                    if not isinstance(p.peer,(types.PeerUser,types.PeerChannel)):continue
                    target=utils.get_peer_id(p.peer)
                    result.add(target)
                    entity=entities.get(target)
                    try: peer_map[target]=utils.get_input_peer(entity)
                    except (TypeError,ValueError,AttributeError):
                        peer_map[target]=types.InputPeerUser(p.peer.user_id,0) if isinstance(p.peer,types.PeerUser) else types.InputPeerChannel(p.peer.channel_id,0)
                if len(result)==previous and offset>0:break
                offset+=len(participants)
                if offset>=total:break
                await asyncio.sleep(0.3)
            self.live_peers[cid]=peer_map
            self.live_channels[cid]=peer
            logging.info('Live ban discovery: returned=%s reported=%s',len(result),total)
            return tuple(sorted(result)),total
        finally:
            await client.disconnect()
    def start_unban_all(self,cid,uid,records):
        if cid in self.unban_jobs or not self.authorized(cid,uid) or not self.can_ban(cid): return False
        if self.store.kind(cid)=='group' or not records: return False
        self.unban_jobs[cid]={'uid':uid,'records':tuple(records),'index':0,'ok':0,'skip':0,'failed':0,'peers':dict(self.live_peers.get(cid,{})),'channel_peer':self.live_channels.get(cid),'retry_at':0,'errors':0,'total_ok':0,'round':1,'started':time.time()}
        return True
    def finish_unban_all(self,cid,reason=''):
        job=self.unban_jobs.pop(cid,None)
        if not job:return
        uid=job['uid']
        t=lambda ar,en:self.ui.tr(uid,ar,en)
        left=len(job['records'])-job['index']
        text=t(f'🔓 نتيجة رفع الحظر الجماعي\nتم رفع الحظر: {job["ok"]}\nتم التجاوز: {job["skip"]}\nغير مؤكد: {job["failed"]}\nلم يعالج: {left}',f'🔓 Bulk unban result\nUnbanned: {job["ok"]}\nSkipped: {job["skip"]}\nUncertain: {job["failed"]}\nNot processed: {left}')
        logging.info('Unban summary: processed=%s success=%s skipped=%s failed=%s remaining=%s',job['index'],job['ok'],job['skip'],job['failed'],left)
        if reason:text+='\n'+reason
        elif any(r[2]=='live' for r in job['records']):
            try:
                ids,total=self.live_bans(cid,uid)
                text+='\n'+t(f'المتبقي وفق قائمة تليجرام: {total}',f'Remaining according to Telegram: {total}')
                if len(ids)<total:text+='\n'+t('القائمة المتاحة جزئية؛ لا يمكن ضمان إزالة كل الحظر.','Accessible list is partial; complete removal cannot be guaranteed.')
            except APIError:text+='\n'+t('تعذر إعادة التحقق من قائمة الحظر.','Could not recheck the live ban list.')
        try:self.ui.send(uid,text,[[self.ui.channel_button(uid,cid)]])
        except APIError:logging.warning('Bulk unban report unavailable')
    async def mt_unban_batch(self,cid,job,limit):
        from telethon import TelegramClient,functions,types,errors
        from telethon.sessions import StringSession
        session=StringSession(self.mt_session)
        client=TelegramClient(session,int(os.environ['API_ID']),os.environ['API_HASH'],receive_updates=False,flood_sleep_threshold=0,request_retries=0,connection_retries=1)
        uid=job['uid']
        t=lambda ar,en:self.ui.tr(uid,ar,en)
        try:
            await client.start(bot_token=os.environ['GUARDIAN_BOT_TOKEN'])
            me=await client.get_me()
            if not me.bot or me.id!=self.bot_id:raise APIError('Identity mismatch')
            self.mt_session=session.save()
            peer=job['channel_peer']
            for _ in range(limit):
                if job['index']>=len(job['records']):break
                target,stamp,state=job['records'][job['index']]
                member_peer=job['peers'].get(target)
                if target in (uid,self.bot_id,cid) or member_peer is None:
                    job['skip']+=1;job['index']+=1;continue
                try:
                    current=await client(functions.channels.GetParticipantRequest(peer,member_peer))
                    participant=current.participant
                    if not isinstance(participant,types.ChannelParticipantBanned) or not getattr(participant.banned_rights,'view_messages',False):
                        self.store.departure_state(cid,target,'unbanned')
                        job['skip']+=1;job['index']+=1;continue
                    # Clear a full ban only. This is not a kick, and never touches active members.
                    await client(functions.channels.EditBannedRequest(peer,member_peer,types.ChatBannedRights(until_date=None)))
                    self.store.departure_state(cid,target,'unbanned')
                    job['ok']+=1;job['index']+=1
                except errors.UserNotParticipantError:
                    # A lookup can report non-membership even for a kicked peer.
                    # Do not mutate a state we cannot confirm; final list reports remaining bans.
                    job['failed']+=1;job['index']+=1
                    logging.info('MTProto unban: participant lookup unavailable')
                except errors.FloodWaitError as exc:
                    job['retry_at']=time.time()+max(1,exc.seconds)+2
                    logging.info('MTProto unban paused for Telegram flood wait: %s seconds',exc.seconds)
                    try:self.ui.send(uid,t(f'⏸ توقف مؤقت حسب حدود تليجرام ({exc.seconds} ثانية). سيستأنف البوت العملية تلقائياً إذا بقيت الصلاحيات.','⏸ Telegram rate limit: '+str(exc.seconds)+' seconds. Resumes automatically if still authorized.'))
                    except APIError:pass
                    return None
                except errors.RPCError as exc:
                    job['failed']+=1;job['index']+=1
                    logging.warning('MTProto unban rejected: %s',type(exc).__name__)
                await asyncio.sleep(0.5)
        finally:
            await client.disconnect()
        return None
    def operator_next_round(self,cid,job):
        """Re-read live list after a round; continue only while making progress."""
        uid=job['uid']
        t=lambda ar,en:self.ui.tr(uid,ar,en)
        ids,total=self.live_bans(cid,uid)
        logging.info('Operator verification: round=%s removed_this_round=%s accessible_remaining=%s reported_remaining=%s',job['round'],job['ok'],len(ids),total)
        if total==0:
            return self.finish_unban_all(cid,t(f'✅ تم التحقق من قائمة تليجرام: المتبقي صفر. مجموع الرفع في هذه العملية: {job["total_ok"]+job["ok"]}.',f'✅ Verified Telegram list: zero remaining. Total lifted in this operation: {job["total_ok"]+job["ok"]}.'))
        if not ids or not job['ok'] or job['round']>=100 or time.time()-job['started']>86400:
            return self.finish_unban_all(cid,t(f'توقفت العملية دون تقدم إضافي أو عند حد التشغيل. العدد المعلن المتبقي: {total}.',f'Stopped without further progress or at execution limit. Reported remaining: {total}.'))
        job['total_ok']+=job['ok']
        job.update(records=tuple((target,0,'live') for target in ids),index=0,ok=0,skip=0,failed=0,peers=dict(self.live_peers.get(cid,{})),channel_peer=self.live_channels.get(cid),retry_at=time.time()+3,round=job['round']+1)
        logging.info('Operator unban continuing: round=%s total_removed=%s queued=%s',job['round'],job['total_ok'],len(ids))
    def step_unban_all(self,cid,limit=10):
        job=self.unban_jobs.get(cid)
        if not job:return
        uid=job['uid'];t=lambda ar,en:self.ui.tr(uid,ar,en)
        if job.get('retry_at',0)>time.time():return
        if job.get('channel_peer') is not None:
            try:
                if not self.authorized(cid,uid) or not self.can_ban(cid):
                    return self.finish_unban_all(cid,t('توقفت العملية: الصلاحيات غير متاحة.','Stopped: authorization unavailable.'))
                reason=asyncio.run(asyncio.wait_for(self.mt_unban_batch(cid,job,limit),timeout=120))
                if reason:return self.finish_unban_all(cid,reason)
                job['errors']=0
                if job.get('operator_request'):
                    logging.info('Operator unban progress: round=%s processed=%s removed=%s total_removed=%s queued=%s',job['round'],job['index'],job['ok'],job['total_ok']+job['ok'],len(job['records']))
                if job['index']>=len(job['records']):
                    if job.get('operator_request'):return self.operator_next_round(cid,job)
                    return self.finish_unban_all(cid)
            except Exception as exc:
                # Respect server retry-after; temporary network failures never end the batch immediately.
                msg=str(exc) if isinstance(exc,APIError) else ''
                transient=(isinstance(exc,(TimeoutError,OSError)) or getattr(exc,'retry_after',0)>0 or 'network unavailable' in msg or 'HTTP 429' in msg or re.search(r'HTTP 5\d\d',msg) or 'Live ban list unavailable' in msg or type(exc).__name__ in ('ServerError','TimedOutError','FloodWaitError','ConnectionError'))
                if transient and job.get('errors',0)<12 and time.time()-job.get('started',time.time())<86400:
                    job['errors']=job.get('errors',0)+1
                    delay=max(30,min(900,30*2**min(job['errors']-1,5)),getattr(exc,'retry_after',0),getattr(exc,'seconds',0))+2
                    job['retry_at']=time.time()+delay
                    logging.info('Unban temporary failure: %s %s; retry in %s seconds; processed=%s',type(exc).__name__,msg,delay,job['index'])
                    return
                logging.warning('MTProto batch stopped: %s %s',type(exc).__name__,msg)
                return self.finish_unban_all(cid,t('توقف التنفيذ بسبب خطأ أو صلاحيات. أعد فحص القائمة.','Stopped due to error or permissions. Rescan the list.'))
            return
        try:
            if not self.authorized(cid,uid) or not self.can_ban(cid):
                return self.finish_unban_all(cid,t('توقفت العملية: الصلاحيات غير متاحة.','Stopped: authorization unavailable.'))
            for _ in range(limit):
                if job['index']>=len(job['records']):break
                target,stamp,state=job['records'][job['index']]
                if target in (uid,self.bot_id) or (state!='live' and self.store.departure(cid,target)!=(stamp,state)):
                    job['skip']+=1;job['index']+=1;continue
                # Only a currently banned account is eligible. Never eject a current member.
                try:
                    member=self.api.call('getChatMember',chat_id=cid,user_id=target)
                    status=member.get('status')
                except APIError as exc:
                    if state!='live' or 'HTTP 400' not in str(exc):raise
                    # Some historical IDs cannot be resolved by Bot API. The safe
                    # only_if_banned operation below still cannot kick a member.
                    status='kicked'
                if status in ('left','member','administrator','creator','restricted'):
                    self.store.departure_state(cid,target,'unbanned')
                    job['skip']+=1;job['index']+=1;continue
                if status!='kicked':
                    job['skip']+=1;job['index']+=1;continue
                if not self.authorized(cid,uid) or not self.can_ban(cid):
                    return self.finish_unban_all(cid,t('توقفت العملية: الصلاحيات تغيرت.','Stopped: permissions changed.'))
                try:
                    result=self.api.call('unbanChatMember',chat_id=cid,user_id=target,only_if_banned=True)
                except APIError as exc:
                    job['failed']+=1;job['index']+=1
                    if 'HTTP 400' in str(exc):
                        time.sleep(0.3)
                        continue
                    return self.finish_unban_all(cid,t('توقف التنفيذ عند خطأ من تليجرام. أعد الاختيار لمعالجة الحالات المتبقية.','Stopped on Telegram error. Select again to process remaining cases.'))
                if result is not True:
                    job['failed']+=1;job['index']+=1
                    continue
                self.store.departure_state(cid,target,'unbanned')
                job['ok']+=1;job['index']+=1
                time.sleep(0.25)
            if job['index']>=len(job['records']):self.finish_unban_all(cid)
        except APIError:
            self.finish_unban_all(cid,t('توقف التنفيذ بسبب تعذر الاتصال بتليجرام.','Stopped: Telegram unavailable.'))
    def ban_departure(self,cid,owner,target,mode,stamp=None):
        if not self.authorized(cid,owner) or not self.subscribed(owner) or not self.can_ban(cid):
            return 'permissions'
        current,since=self.store.leaver_mode(cid)
        d=self.store.departure(cid,target)
        if current!=mode or not d or d[1]!='pending' or d[0]<since or time.time()-d[0]>86400 or (stamp is not None and d[0]!=stamp):
            return 'no_pending'
        if target in (owner,self.bot_id):
            self.store.departure_state(cid,target,'protected')
            return 'protected'
        member=self.api.call('getChatMember',chat_id=cid,user_id=target)
        if member.get('status')!='left' or member.get('user',{}).get('is_bot'):
            self.store.departure_state(cid,target,'skipped')
            return 'skipped'
        # Mark before making the mutation; ambiguous network failures require manual inspection.
        self.store.departure_state(cid,target,'attempted')
        try:
            result=self.api.call('banChatMember',chat_id=cid,user_id=target)
            if result is not True: return 'uncertain'
        except APIError:
            return 'uncertain'
        self.store.departure_state(cid,target,'banned')
        return 'banned'
    def handle_departure(self,e,r):
        if not r or not r[3]: return
        cid,owner=r[:2]
        old,new=e['old_chat_member'],e['new_chat_member']
        user=new.get('user',{})
        target=user.get('id')
        stamp=e.get('date',0)
        if not isinstance(target,int) or target<=0 or target in (owner,self.bot_id) or user.get('is_bot'): return
        # Voluntary departure only; ignore kicks, admin removals and membership changes.
        if not (old.get('status')=='member' or (old.get('status')=='restricted' and old.get('is_member') is True)) or new.get('status')!='left' or e.get('from',{}).get('id')!=target: return
        mode,since=self.store.leaver_mode(cid)
        if mode=='off' or stamp<since or not 0<=time.time()-stamp<=300: return
        if not self.authorized(cid,owner) or not self.subscribed(owner): return
        if not self.store.record_departure(cid,target,stamp): return
        t=lambda ar,en:self.ui.tr(owner,ar,en)
        if mode=='manual':
            name=(' @'+user['username']) if user.get('username') else (' '+str(user.get('first_name','')).strip() if user.get('first_name') else '')
            private=t('🚪 مغادرة جديدة\nغادر عضو القناة طوعاً.'+name+'\nهل ترغب بمنعه من العودة؟','🚪 New departure\nA member left voluntarily.'+name+'\nPrevent them from rejoining?')
            public=t('🚪 تم رصد مغادرة عضو. القرار بانتظار مراجعة الإدارة.','🚪 A member left. Awaiting administrator review.')
            self.notify(r,private,public,[[{'text':t('🚫 حظر','🚫 Ban'),'callback_data':f'lb:{cid}:{target}:{stamp}'},{'text':t('✅ تجاهل','✅ Ignore'),'callback_data':f'li:{cid}:{target}:{stamp}'}]])
        elif mode=='auto':
            result=self.ban_departure(cid,owner,target,'auto',stamp)
            message=self.departure_message(owner,result)
            public=message if result=='banned' else None
            self.notify(r,t('🚪 حماية المغادرين','🚪 Leaver protection')+'\n'+message,public,
                [[{'text':t('🔓 إدارة الحظر','🔓 Manage bans'),'callback_data':f'ui:bans:{cid}'}]])
    def handle_callback(self,cb):
        uid=cb.get('from',{}).get('id')
        chat=cb.get('message',{}).get('chat',{})
        if chat.get('type')!='private' or chat.get('id')!=uid: return
        data=cb.get('data','')
        if data.startswith('ui:'):
            try: return self.ui.callback(cb)
            except (ValueError,APIError):
                self.ui.send(uid,self.ui.tr(uid,'تعذر تنفيذ الطلب. حاول مرة أخرى من القائمة.','Unable to complete the request. Try again from the menu.'),[[self.ui.home_button(uid)]])
                return
        try:
            action,cid,target,stamp=data.split(':')
            cid,target,stamp=map(int,(cid,target,stamp))
            if action not in ('lb','li') or not self.authorized(cid,uid):
                raise ValueError()
            d=self.store.departure(cid,target)
            if self.store.leaver_mode(cid)[0]!='manual' or d!=(stamp,'pending') or time.time()-stamp>86400:
                raise ValueError()
            if action=='lb' and not self.subscribed(uid):
                self.api.call('answerCallbackQuery',callback_query_id=cb['id'])
                return self.ui.subscription(uid)
            if action=='li':
                self.store.departure_state(cid,target,'ignored')
                result='ignored'
            else:
                result=self.ban_departure(cid,uid,target,'manual',stamp)
            self.api.call('answerCallbackQuery',callback_query_id=cb['id'],text=self.ui.tr(uid,'تمت معالجة الطلب','Request processed'))
            self.ui.send(uid,self.departure_message(uid,result),[[self.ui.channel_button(uid,cid)]])
            if result=='banned':
                r=self.store.channel(cid)
                mode,target_chat=self.store.notification_route(cid)
                if mode in ('public','both') and self.subscribed(uid):
                    try:
                        if self.public_target(cid,uid,target_chat):
                            self.api.send(target_chat,'🛡️ Elle Guardian\n\n'+self.departure_message(uid,result),link_preview_options={'is_disabled':True})
                    except APIError: logging.warning('Public notification unavailable')
        except (ValueError,APIError):
            self.api.call('answerCallbackQuery',callback_query_id=cb['id'],text='Expired or unauthorized',show_alert=True)
    def handle(self,u):
        if 'callback_query' in u: return self.handle_callback(u['callback_query'])
        if 'my_chat_member' in u:
            e=u['my_chat_member']; ch=e['chat']
            if ch.get('type') not in SUPPORTED_CHATS: return
            r=self.store.channel(ch['id'])
            if not r or not r[3]: return
            old,new=e['old_chat_member'],e['new_chat_member']
            if new.get('status')!='administrator':
                self.store.disable(ch['id'])
                self.api.send(r[1],'⚠️ توقفت مراقبة إحدى قنواتك المسجلة بسبب فقدان صلاحية البوت. أعد الربط بعد التحقق.\nMonitoring stopped for a registered channel after bot admin access was lost. Re-link after checking.')
            elif admin_change(old,new):
                t=lambda ar,en:self.ui.tr(r[1],ar,en)
                self.notify(r,t('⚠️ تغيرت صلاحيات بوت الحماية.','⚠️ Guardian permissions changed.'),t('🛡️ تم رصد تغيير في إعدادات الحماية.','🛡️ Protection settings changed.'))
            return
        if 'chat_member' in u:
            e=u['chat_member']; ch=e['chat']
            if ch.get('type') not in SUPPORTED_CHATS: return
            old,new=e['old_chat_member'],e['new_chat_member']
            r=self.store.channel(ch['id'])
            target=new.get('user',{}).get('id')
            if r and r[3] and target and (new.get('status') in ('member','administrator','creator') or (new.get('status')=='restricted' and new.get('is_member') is True)):
                d=self.store.departure(ch['id'],target)
                if d and d[1]=='pending' and e.get('date',0)>=d[0]:
                    self.store.departure_state(ch['id'],target,'rejoined')
            self.handle_departure(e,r)
            if admin_change(old,new):
                r=self.store.channel(ch['id'])
                if not r or not r[3]: return
                user=new.get('user',{})
                name=user.get('username') or user.get('first_name') or 'Unknown'
                a,b=admin_signature(old),admin_signature(new)
                t=lambda ar,en:self.ui.tr(r[1],ar,en)
                self.notify(r,t(f'⚠️ تغيّر إداري\nالحساب: {name}\nراجع تدقيق المشرفين لمعرفة التفاصيل.',f'⚠️ Administrator change\nAccount: {name}\nOpen Admin audit for details.'),t('⚠️ تم رصد تغيير في إدارة القناة.','⚠️ An administrator change was detected.'))
            return
        for key in ('channel_post','edited_channel_post','message','edited_message'):
            if key not in u: continue
            msg=u[key]; group=msg['chat'].get('type') in ('group','supergroup')
            if key in ('message','edited_message') and not group: continue
            r=self.store.channel(msg['chat']['id'])
            if not r or not r[3]: return
            if group and (msg.get('from',{}).get('is_bot') or msg.get('sender_chat',{}).get('id')==msg['chat']['id']): return
            unknown=unapproved(post_domains(msg),self.store.domains(r[0])) if r[4] else []
            # In groups, only link alerts; ordinary conversation is never broadcast as activity.
            if unknown or (r[5] and not group):
                event='تعديل منشور | Post edited' if key.startswith('edited') else 'منشور جديد | New post'
                notice=f'{event}\nMessage ID: {msg["message_id"]}'
                if unknown: notice+='\n⚠️ نطاقات غير معتمدة (ليست حكماً بأنها ضارة) | Unapproved domains (not proof of harm):\n'+', '.join(unknown)
                t=lambda ar,en:self.ui.tr(r[1],ar,en)
                event=t('تعديل منشور','Post edited') if key.startswith('edited') else t('منشور جديد','New post')
                private='📝 '+event
                if unknown:private+='\n'+t('نطاقات غير معتمدة (ليست بالضرورة ضارة):','Unapproved domains (not necessarily harmful):')+'\n'+', '.join(unknown)
                # Never broadcast raw URLs or identifiers. Ignore Guardian's own posts to prevent loops.
                # Channel posts may not expose the bot sender; suppress all posts matching our fixed prefix.
                if (msg.get('text') or msg.get('caption') or '').startswith('🛡️ Elle Guardian\n\n'): return
                public=t('📝 تم رصد نشاط جديد في منشورات القناة.','📝 Channel post activity detected.')
                if unknown:public=t('🔗 تم رصد رابط غير معتمد. ستراجعه الإدارة.','🔗 An unapproved link was detected. Administrators can review it.')
                self.notify(r,private,public)
            return
        msg=u.get('message',{})
        if msg.get('chat',{}).get('type')!='private': return
        uid=msg.get('from',{}).get('id')
        if not uid or msg['chat']['id']!=uid: return
        if self.ui.input(msg): return
        parts=msg.get('text','').strip().split()
        if not parts: return
        cmd=parts[0].split('@')[0].lower()
        try:
            if cmd in ('/start','/menu','/help'):
                return self.ui.home(uid)
            if cmd=='/language':
                return self.ui.language(uid)
            if cmd=='/guide':
                return self.ui.guide(uid)
            # Allow recovery actions even when the owner cannot verify subscription.
            safe=(cmd in ('/channels','/support','/commands','/unlink','/unban') or
                  (cmd=='/leavers' and (len(parts)==2 or (len(parts)==3 and parts[2]=='off'))) or
                  (cmd in ('/links','/posts') and len(parts)==3 and parts[2]=='off'))
            if not safe and not self.subscribed(uid):
                return self.ui.subscription(uid)
            if cmd=='/commands':
                self.api.send(uid,'🛡️ Elle Guardian\nمراقبة أمن القنوات | Channel security\nأضف البوت مشرفاً ثم اربط القناة من حساب المالك فقط.\nAdd bot as admin and link from the channel owner account.\n/link @channel or -100…\n/channels\n/audit CHANNEL_ID\n/links CHANNEL_ID on|off\n/posts CHANNEL_ID on|off\n/allow CHANNEL_ID example.com\n/deny CHANNEL_ID example.com\n/unlink CHANNEL_ID\n/leavers CHANNEL_ID off|manual|auto\n/leavers CHANNEL_ID auto confirm (permanent bans)\n/leaverlist CHANNEL_ID\n/unban CHANNEL_ID USER_ID\nحظر المغادرين اختياري ومعطل افتراضياً | Leaver bans off by default.\nSecurity monitoring is not an account takeover guarantee.\n/support — الدعم الفني | Support',reply_markup={'inline_keyboard':[[{'text':'💬 الدعم الفني | Contact support','url':'https://t.me/ElleConnectBot'}]]})
                return
            if cmd=='/support':
                self.api.send(uid,'💬 Elle Connect | الدعم الفني الرسمي',reply_markup={'inline_keyboard':[[{'text':'تواصل معنا | Contact us','url':'https://t.me/ElleConnectBot'}]]})
                return
            if cmd=='/channels':
                return self.ui.channels(uid)
            if cmd=='/link' and len(parts)==2:
                ref=parts[1]
                if not re.fullmatch(r'@[A-Za-z0-9_]{4,32}|-\d{5,19}',ref): raise ValueError()
                chat=self.api.call('getChat',chat_id=int(ref) if ref.startswith('-') else ref)
                cid=chat['id']
                if chat.get('type') not in SUPPORTED_CHATS or not self.bot_admin(cid) or not self.owner(cid,uid):
                    self.api.send(uid,'يلزم أن تكون مالك القناة والبوت مشرفاً | Channel owner and bot admin required.')
                    return
                if len(self.store.channels(uid))>=10 and not self.store.channel(cid): raise ValueError()
                self.store.register(cid,uid,chat.get('title','Chat'))
                self.store.set_setting_kind(cid,chat['type'])
                self.api.send(uid,f'✅ تم الربط | Linked: {cid}\nAdmin alerts on. Link alerts are opt-in. Post alerts apply to channels.\n/audit {cid}')
                return
            if cmd=='/unlink' and len(parts)==2:
                cid=int(parts[1]); r=self.store.channel(cid)
                if r and r[1]==uid: self.store.disable(cid)
                self.api.send(uid,'تم إيقاف الربط | Monitoring disabled.')
                return
            if cmd in ('/leavers','/leaverlist','/unban') and len(parts)>=2:
                cid=int(parts[1])
                if not self.authorized(cid,uid):
                    self.api.send(uid,'غير مصرح | Owner authorization required.')
                    return
                if cmd=='/leavers':
                    if len(parts)==2:
                        self.api.send(uid,'Mode: '+self.store.leaver_mode(cid)[0]+'\n/leavers CHANNEL_ID off|manual|auto')
                        return
                    mode=parts[2]
                    if mode not in ('off','manual','auto'): raise ValueError()
                    if mode=='auto' and parts[3:]!=['confirm']:
                        self.api.send(uid,f'⚠️ هذا يمنع المغادرين طوعاً من العودة حتى رفع الحظر. | Permanently bans voluntary leavers until unbanned.\nTo enable: /leavers {cid} auto confirm')
                        return
                    if mode!='auto' and len(parts)!=3: raise ValueError()
                    if mode!='off' and not self.can_ban(cid):
                        self.api.send(uid,'امنح البوت صلاحية حظر المستخدمين | Bot needs ban permission.')
                        return
                    self.store.set_leaver_mode(cid,mode)
                    self.api.send(uid,'تم ضبط وضع حظر المغادرين | Leaver ban mode: '+mode)
                    return
                if cmd=='/leaverlist' and len(parts)==2:
                    rows=self.store.pending_departures(cid)
                    self.api.send(uid,'Pending (24h) | المغادرون بانتظار المراجعة:\n'+'\n'.join(str(x[0]) for x in rows) if rows else 'لا طلبات | No pending departures.')
                    return
                if cmd=='/unban' and len(parts)==3:
                    target=int(parts[2])
                    if target<=0 or not self.can_ban(cid): raise ValueError()
                    d=self.store.departure(cid,target)
                    if not d or d[1] not in ('banned','attempted'):
                        self.api.send(uid,'هذا الحساب ليس ضمن حالات حظر المغادرين المسجلة | No recorded leaver ban.')
                        return
                    result=self.api.call('unbanChatMember',chat_id=cid,user_id=target,only_if_banned=True)
                    if result is True: self.store.departure_state(cid,target,'unbanned')
                    self.api.send(uid,'رفع الحظر | Unban: '+str(result))
                    return
                raise ValueError()
            if cmd in ('/audit','/links','/posts','/allow','/deny') and len(parts)>=2:
                cid=int(parts[1])
                if not self.authorized(cid,uid):
                    self.api.send(uid,'غير مصرح | Owner authorization required.')
                    return
                if cmd=='/audit' and len(parts)==2:
                    return self.ui.admin_audit(uid,cid)
                if cmd in ('/links','/posts') and len(parts)==3 and parts[2] in ('on','off'):
                    self.store.mode(cid,cmd[1:],parts[2]=='on')
                    self.api.send(uid,'تم التحديث | Updated.')
                    return
                if cmd in ('/allow','/deny') and len(parts)==3:
                    d=parts[2].lower().rstrip('.')
                    if not re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+',d): raise ValueError()
                    self.store.allow(cid,d,cmd=='/allow')
                    self.api.send(uid,'تم التحديث | Updated.')
                    return
            self.api.send(uid,'/help')
        except (ValueError,APIError):
            self.api.send(uid,'تعذر التنفيذ. تحقق من الصلاحيات والأمر | Check permissions and command.')
def main():
    logging.basicConfig(level=logging.INFO)
    token=os.getenv('GUARDIAN_BOT_TOKEN','')
    if not token: raise SystemExit('Set GUARDIAN_BOT_TOKEN')
    path=Path(os.getenv('DATA_DIR','/data'));path.mkdir(parents=True,exist_ok=True)
    dbpath=path/'guardian.sqlite3'
    storage=None
    if os.getenv('GUARDIAN_S3_BUCKET'):
        storage=BucketStorage()
        storage.restore(dbpath)
    elif os.getenv('REQUIRE_BUCKET','0')=='1':
        raise SystemExit('Configure durable storage before starting')
    store=Store(dbpath)
    if storage: storage.save(store,dbpath)
    api=API(token)
    me=api.call('getMe')
    if not me.get('is_bot') or me.get('username','').lower()!=os.getenv('GUARDIAN_USERNAME','ElleGuardianBot').lower(): raise SystemExit('Wrong bot token')
    api.call('deleteWebhook',drop_pending_updates=False)
    try:
        api.call('setMyCommands',commands=[{'command':'start','description':'Main menu | القائمة الرئيسية'},{'command':'channels','description':'My channels | قنواتي'},{'command':'language','description':'Language | اللغة'},{'command':'support','description':'Support | الدعم الفني'},{'command':'commands','description':'Advanced commands | الأوامر المتقدمة'}])
    except APIError: logging.warning('Command menu setup failed')
    bot=Guardian(api,store,me['id'])
    try:
        ref=os.getenv('REQUIRED_CHANNEL_ID','@elle_msz8')
        official=int(ref) if ref.lstrip('-').isdigit() else ref
        status=api.call('getChatMember',chat_id=official,user_id=me['id']).get('status')
        logging.info('Required channel verification ready=%s',status in ('administrator','creator'))
    except APIError:
        logging.warning('Required channel verification ready=False')
    logging.info('Elle Guardian V1.9 resilient unban started: @%s',me['username'])
    # A deliberately scoped, one-time infrastructure operator request.
    # Claim durably before any Telegram mutation; never replay on restart.
    request=os.getenv('ONE_SHOT_UNBAN_REQUEST','')
    if re.fullmatch(r'[A-Za-z0-9_-]{1,80}',request) and storage is not None:
        key='operator-unban:'+request
        claimed=store.db.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
        if not claimed:
            with store.db:
                store.db.execute('INSERT INTO settings VALUES(?,?)',(key,'claimed'))
            storage.save(store,dbpath)
            try:
                ref=os.environ['ONE_SHOT_UNBAN_CHAT']
                uid=int(os.environ['ONE_SHOT_UNBAN_OWNER'])
                if not re.fullmatch(r'@[A-Za-z0-9_]{4,32}',ref):raise ValueError('Invalid scope')
                chat=api.call('getChat',chat_id=ref)
                cid=chat['id']
                if chat.get('type')!='channel' or chat.get('username','').lower()!=ref[1:].lower():
                    raise APIError('Scope mismatch')
                if not bot.authorized(cid,uid) or not bot.can_ban(cid):
                    raise APIError('Owner or administrator authorization unavailable')
                ids,total=bot.live_bans(cid,uid)
                logging.info('Operator unban discovery: accessible=%s reported=%s',len(ids),total)
                if not ids:
                    logging.info('Operator unban completed without mutations: reported_remaining=%s',total)
                elif bot.start_unban_all(cid,uid,tuple((target,0,'live') for target in ids)):
                    bot.unban_jobs[cid]['operator_request']=request
                    logging.info('Operator unban queued: count=%s',len(ids))
                else:
                    logging.warning('Operator unban could not start')
            except Exception as exc:
                logging.warning('Operator unban aborted: %s (%s)',type(exc).__name__,str(exc) if isinstance(exc,APIError) else 'configuration or connection error')
    while True:
        try:
            for u in api.call('getUpdates',offset=store.offset(),timeout=1 if bot.unban_jobs else 30,allowed_updates=['message','edited_message','chat_member','my_chat_member','channel_post','edited_channel_post','callback_query']):
                try: bot.handle(u)
                except Exception as exc: logging.warning('Event failed: %s',type(exc).__name__)
                store.save_offset(u['update_id']+1)
                if storage:
                    while True:
                        try:
                            storage.save(store,dbpath)
                            break
                        except Exception as exc:
                            logging.warning('Snapshot unavailable (%s); polling paused',type(exc).__name__)
                            time.sleep(15)
            for cid in list(bot.unban_jobs):
                bot.step_unban_all(cid)
                if storage:
                    while True:
                        try:
                            storage.save(store,dbpath)
                            break
                        except Exception as exc:
                            logging.warning('Snapshot unavailable (%s); polling paused',type(exc).__name__)
                            time.sleep(15)
        except APIError:
            logging.warning('Polling temporarily unavailable');time.sleep(5)
if __name__=='__main__': main()
