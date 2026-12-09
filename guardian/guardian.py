"""Elle Guardian: owner-authorized, read-only channel security monitoring."""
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
    pass

class API:
    def __init__(self,token):
        self.url='https://api.telegram.org/bot'+token+'/'
    def call(self,method,**params):
        req=urllib.request.Request(self.url+method,data=json.dumps(params).encode(),headers={'Content-Type':'application/json'})
        try:
            with urllib.request.urlopen(req,timeout=45) as r: result=json.load(r)
        except urllib.error.HTTPError as e:
            raise APIError('Telegram HTTP '+str(e.code)) from None
        except (urllib.error.URLError,TimeoutError,OSError):
            raise APIError('Telegram network unavailable') from None
        if not result.get('ok'): raise APIError('Telegram rejected request')
        return result['result']
    def send(self,uid,text,**kwargs):
        return self.call('sendMessage',chat_id=uid,text=text,**kwargs)
    def copy(self,target,source,mid):
        return self.call('copyMessage',chat_id=target,from_chat_id=source,message_id=mid)


ADMIN={'creator','administrator'}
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
        """)
    def channel(self,cid):
        return self.db.execute('SELECT cid,uid,title,active,links,posts FROM channels WHERE cid=?',(cid,)).fetchone()
    def register(self,cid,uid,title):
        old=self.channel(cid)
        with self.db:
            if old and old[1]!=uid:
                self.db.execute('DELETE FROM channels WHERE cid=?',(cid,))
                self.db.execute('DELETE FROM domains WHERE cid=?',(cid,))
            self.db.execute('INSERT INTO channels(cid,uid,title) VALUES(?,?,?) ON CONFLICT(cid) DO UPDATE SET title=excluded.title,active=1',(cid,uid,title))
    def channels(self,uid):
        return self.db.execute('SELECT cid,title,active FROM channels WHERE uid=? ORDER BY cid',(uid,)).fetchall()
    def disable(self,cid):
        with self.db: self.db.execute('UPDATE channels SET active=0 WHERE cid=?',(cid,))
    def mode(self,cid,key,on):
        if key not in ('links','posts'): raise ValueError('mode')
        with self.db: self.db.execute(f'UPDATE channels SET {key}=? WHERE cid=?',(int(on),cid))
    def allow(self,cid,d,enabled):
        with self.db:
            if enabled: self.db.execute('INSERT OR IGNORE INTO domains VALUES(?,?)',(cid,d))
            else: self.db.execute('DELETE FROM domains WHERE cid=? AND domain=?',(cid,d))
    def domains(self,cid):
        return [r[0] for r in self.db.execute('SELECT domain FROM domains WHERE cid=? ORDER BY domain',(cid,))]
    def offset(self):
        r=self.db.execute("SELECT value FROM settings WHERE key='offset'").fetchone()
        return int(r[0]) if r else 0
    def save_offset(self,n):
        with self.db: self.db.execute("INSERT OR REPLACE INTO settings VALUES('offset',?)",(str(n),))
class Guardian:
    def __init__(self,api,store,bot_id):
        self.api,self.store,self.bot_id=api,store,bot_id
    def owner(self,cid,uid):
        return self.api.call('getChatMember',chat_id=cid,user_id=uid).get('status')=='creator'
    def bot_admin(self,cid):
        return self.api.call('getChatMember',chat_id=cid,user_id=self.bot_id).get('status')=='administrator'
    def authorized(self,cid,uid):
        r=self.store.channel(cid)
        return bool(r and r[1]==uid and r[3] and self.bot_admin(cid) and self.owner(cid,uid))
    def notify(self,r,text):
        if not r or not r[3]: return
        cid,uid,title,*_=r
        if not self.bot_admin(cid) or not self.owner(cid,uid):
            self.store.disable(cid)
            return
        self.api.send(uid,'🛡️ Elle Guardian\n'+title+'\n'+text,link_preview_options={'is_disabled':True})
    def handle(self,u):
        if 'my_chat_member' in u:
            e=u['my_chat_member']; ch=e['chat']
            if ch.get('type')!='channel': return
            r=self.store.channel(ch['id'])
            if not r or not r[3]: return
            old,new=e['old_chat_member'],e['new_chat_member']
            if new.get('status')!='administrator':
                self.store.disable(ch['id'])
                self.api.send(r[1],'⚠️ توقفت مراقبة إحدى قنواتك المسجلة بسبب فقدان صلاحية البوت. أعد الربط بعد التحقق.\nMonitoring stopped for a registered channel after bot admin access was lost. Re-link after checking.')
            elif admin_change(old,new):
                self.notify(r,'⚠️ تغيرت صلاحيات بوت الحماية | Guardian permissions changed.')
            return
        if 'chat_member' in u:
            e=u['chat_member']; ch=e['chat']
            if ch.get('type')!='channel': return
            old,new=e['old_chat_member'],e['new_chat_member']
            if admin_change(old,new):
                r=self.store.channel(ch['id'])
                if not r or not r[3]: return
                user=new.get('user',{})
                name=user.get('username') or user.get('first_name') or 'Unknown'
                a,b=admin_signature(old),admin_signature(new)
                self.notify(r,f'⚠️ تغيّر إداري | Administrator change\n{name} ({user.get("id")})\n{a[0]} → {b[0]}\nAdded: {", ".join(sorted(set(b[1])-set(a[1]))) or "-"}\nRemoved: {", ".join(sorted(set(a[1])-set(b[1]))) or "-"}')
            return
        for key in ('channel_post','edited_channel_post'):
            if key not in u: continue
            msg=u[key]; r=self.store.channel(msg['chat']['id'])
            if not r or not r[3]: return
            unknown=unapproved(post_domains(msg),self.store.domains(r[0])) if r[4] else []
            if unknown or r[5]:
                event='تعديل منشور | Post edited' if key.startswith('edited') else 'منشور جديد | New post'
                notice=f'{event}\nMessage ID: {msg["message_id"]}'
                if unknown: notice+='\n⚠️ نطاقات غير معتمدة (ليست حكماً بأنها ضارة) | Unapproved domains (not proof of harm):\n'+', '.join(unknown)
                self.notify(r,notice)
            return
        msg=u.get('message',{})
        if msg.get('chat',{}).get('type')!='private': return
        uid=msg.get('from',{}).get('id')
        if not uid or msg['chat']['id']!=uid: return
        parts=msg.get('text','').strip().split()
        if not parts: return
        cmd=parts[0].split('@')[0].lower()
        try:
            if cmd in ('/start','/help'):
                self.api.send(uid,'🛡️ Elle Guardian\nمراقبة أمن القنوات | Read-only channel security\nأضف البوت مشرفاً ثم اربط القناة من حساب المالك فقط.\nAdd bot as admin and link from the channel owner account.\n/link @channel or -100…\n/channels\n/audit CHANNEL_ID\n/links CHANNEL_ID on|off\n/posts CHANNEL_ID on|off\n/allow CHANNEL_ID example.com\n/deny CHANNEL_ID example.com\n/unlink CHANNEL_ID\nلا حذف أو حظر تلقائي | No automatic deletion or bans.\nSecurity monitoring is not an account takeover guarantee.')
                return
            if cmd=='/channels':
                self.api.send(uid,'\n'.join(f'{cid}: {title} ({"active" if active else "paused"})' for cid,title,active in self.store.channels(uid)) or 'لا قنوات | No channels')
                return
            if cmd=='/link' and len(parts)==2:
                ref=parts[1]
                if not re.fullmatch(r'@[A-Za-z0-9_]{4,32}|-100\d{5,16}',ref): raise ValueError()
                chat=self.api.call('getChat',chat_id=int(ref) if ref.startswith('-') else ref)
                cid=chat['id']
                if chat.get('type')!='channel' or not self.bot_admin(cid) or not self.owner(cid,uid):
                    self.api.send(uid,'يلزم أن تكون مالك القناة والبوت مشرفاً | Channel owner and bot admin required.')
                    return
                if len(self.store.channels(uid))>=10 and not self.store.channel(cid): raise ValueError()
                self.store.register(cid,uid,chat.get('title','Channel'))
                self.api.send(uid,f'✅ تم الربط | Linked: {cid}\nAdmin alerts on. Post and link alerts are opt-in.\n/audit {cid}')
                return
            if cmd=='/unlink' and len(parts)==2:
                cid=int(parts[1]); r=self.store.channel(cid)
                if r and r[1]==uid: self.store.disable(cid)
                self.api.send(uid,'تم إيقاف الربط | Monitoring disabled.')
                return
            if cmd in ('/audit','/links','/posts','/allow','/deny') and len(parts)>=2:
                cid=int(parts[1])
                if not self.authorized(cid,uid):
                    self.api.send(uid,'غير مصرح | Owner authorization required.')
                    return
                if cmd=='/audit' and len(parts)==2:
                    admins=self.api.call('getChatAdministrators',chat_id=cid,return_bots=True)
                    rows=[f'{a["user"]["id"]}: {a["status"]}\n'+', '.join(admin_signature(a)[1]) for a in admins]
                    out='🛡️ Security audit | مراجعة الصلاحيات\n'+'\n'.join(rows)
                    for i in range(0,len(out),3500): self.api.send(uid,out[i:i+3500])
                    return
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
    bot=Guardian(api,store,me['id'])
    logging.info('Elle Guardian started: @%s',me['username'])
    while True:
        try:
            for u in api.call('getUpdates',offset=store.offset(),timeout=30,allowed_updates=['message','chat_member','my_chat_member','channel_post','edited_channel_post']):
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
        except APIError:
            logging.warning('Polling temporarily unavailable');time.sleep(5)
if __name__=='__main__': main()
