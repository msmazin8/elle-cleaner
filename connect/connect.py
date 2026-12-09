"""Elle Connect: private, owner-operated Telegram support desk."""
import json
import logging
import os
import sqlite3
import time
import urllib.request
import urllib.error
from pathlib import Path

CATEGORIES = {
    'support': 'الدعم الفني | Technical support',
    'bug': 'الإبلاغ عن مشكلة | Bug report',
    'idea': 'اقتراح فكرة | Suggestion',
    'admin': 'مراسلة الإدارة | Contact admin',
    'partner': 'التعاون | Partnership',
}
MENU = {'inline_keyboard': [[{'text': title, 'callback_data': 'cat:'+key}] for key,title in CATEGORIES.items()]}
NOTICE = ('💜 Elle Connect | الدعم الفني\n'
          'اختر نوع الطلب. سيتم إرسال الرسائل والملفات التي ترسلها إلى إدارة Elle Bots للرد عليك. '
          'لا ترسل كلمات مرور أو رموز تحقق أو بيانات حساسة. حساب الإدارة الشخصي لا يظهر لك.\n\n'
          'Choose a category. Messages and files you send are shared with Elle Bots support for a reply. '
          'Do not send passwords, verification codes or sensitive data. /cancel closes your ticket.\n'
          'Privacy: routing IDs and ticket status are stored; content remains in Telegram.')

class Store:
    def __init__(self,path):
        self.db=sqlite3.connect(path)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS users(uid INTEGER PRIMARY KEY, category TEXT, blocked INTEGER DEFAULT 0, last REAL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS tickets(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL, category TEXT NOT NULL, opened REAL NOT NULL, closed REAL);
        CREATE TABLE IF NOT EXISTS routes(mid INTEGER PRIMARY KEY, ticket INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        """)
    def choose(self,uid,category):
        with self.db:
            self.db.execute('INSERT INTO users(uid,category) VALUES(?,?) ON CONFLICT(uid) DO UPDATE SET category=excluded.category',(uid,category))
    def user(self,uid):
        return self.db.execute('SELECT category,blocked,last FROM users WHERE uid=?',(uid,)).fetchone()
    def ticket(self,uid):
        row=self.db.execute('SELECT id,category FROM tickets WHERE uid=? AND closed IS NULL ORDER BY id DESC LIMIT 1',(uid,)).fetchone()
        if row: return row
        category=self.user(uid)[0]
        with self.db:
            cur=self.db.execute('INSERT INTO tickets(uid,category,opened) VALUES(?,?,?)',(uid,category,time.time()))
        return cur.lastrowid,category
    def rate(self,uid,now):
        row=self.user(uid)
        if not row or row[1] or now-row[2]<3: return False
        with self.db: self.db.execute('UPDATE users SET last=? WHERE uid=?',(now,uid))
        return True
    def route(self,mid,ticket):
        with self.db: self.db.execute('INSERT OR REPLACE INTO routes VALUES(?,?)',(mid,ticket))
    def lookup(self,mid):
        return self.db.execute('SELECT t.id,t.uid,t.closed FROM routes r JOIN tickets t ON t.id=r.ticket WHERE r.mid=?',(mid,)).fetchone()
    def by_id(self,ticket):
        return self.db.execute('SELECT id,uid,closed FROM tickets WHERE id=?',(ticket,)).fetchone()
    def close(self,ticket):
        with self.db: self.db.execute('UPDATE tickets SET closed=? WHERE id=? AND closed IS NULL',(time.time(),ticket))
    def close_user(self,uid):
        with self.db: self.db.execute('UPDATE tickets SET closed=? WHERE uid=? AND closed IS NULL',(time.time(),uid))
    def block(self,uid,flag):
        with self.db: self.db.execute('INSERT INTO users(uid,blocked) VALUES(?,?) ON CONFLICT(uid) DO UPDATE SET blocked=excluded.blocked',(uid,int(flag)))
        if flag: self.close_user(uid)
    def stats(self):
        return self.db.execute('SELECT count(*),sum(closed IS NULL),count(DISTINCT uid) FROM tickets').fetchone()
    def offset(self):
        row=self.db.execute("SELECT value FROM config WHERE key='offset'").fetchone()
        return int(row[0]) if row else 0
    def save_offset(self,offset):
        with self.db: self.db.execute("INSERT OR REPLACE INTO config VALUES('offset',?)",(str(offset),))

class BucketStorage:
    """Private single-writer SQLite snapshots; no message content is stored."""
    KEY='elle-connect/v1/connect.sqlite3'
    def __init__(self):
        import boto3
        from botocore.config import Config
        self.bucket=os.environ['CONNECT_S3_BUCKET']
        self.client=boto3.client('s3',endpoint_url=os.environ['CONNECT_S3_ENDPOINT'],
            region_name=os.getenv('CONNECT_S3_REGION','auto'),
            config=Config(s3={'addressing_style':('virtual' if os.getenv('CONNECT_S3_STYLE','virtual-host')=='virtual-host' else 'path')},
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

class Desk:
    def __init__(self,api,store,owner):
        self.api,self.store,self.owner=api,store,owner
    def handle(self,update):
        cb=update.get('callback_query')
        if cb:
            uid=cb['from']['id']
            msg=cb.get('message',{})
            if msg.get('chat',{}).get('type')!='private' or msg['chat']['id']!=uid: return
            self.api.call('answerCallbackQuery',callback_query_id=cb['id'])
            data=cb.get('data','')
            row=self.store.user(uid)
            if uid==self.owner or (row and row[1]): return
            if data.startswith('cat:') and data[4:] in CATEGORIES:
                self.store.close_user(uid)
                self.store.choose(uid,data[4:])
                self.api.send(uid,'✅ '+CATEGORIES[data[4:]]+'\nأرسل رسالتك الآن | Send your message now.')
            return
        msg=update.get('message')
        if not msg or msg.get('chat',{}).get('type')!='private': return
        uid=msg.get('from',{}).get('id')
        if uid is None or msg['chat']['id']!=uid or msg.get('from',{}).get('is_bot'): return
        text=msg.get('text','')
        cmd=text.split(maxsplit=1)[0].split('@')[0].lower() if text else ''
        arg=text.split(maxsplit=1)[1].strip() if len(text.split(maxsplit=1))>1 else ''
        if uid==self.owner:
            return self.admin(msg,cmd,arg)
        row=self.store.user(uid)
        if row and row[1]: return
        if cmd in ('/start','/help','/new'):
            if cmd=='/new':
                self.store.close_user(uid)
                self.store.choose(uid,None)
            self.api.send(uid,NOTICE,reply_markup=MENU)
            return
        if cmd=='/cancel':
            self.store.close_user(uid)
            self.store.choose(uid,None)
            self.api.send(uid,'تم إغلاق الطلب | Ticket closed.')
            return
        if cmd.startswith('/'):
            self.api.send(uid,'/start • /new • /cancel')
            return
        if not row or not row[0]:
            self.api.send(uid,NOTICE,reply_markup=MENU)
            return
        if not self.store.rate(uid,time.time()):
            self.api.send(uid,'انتظر 3 ثوانٍ بين الرسائل | Please wait 3 seconds between messages.')
            return
        if not any(k in msg for k in ('text','photo','video','document','audio','voice','animation','video_note','sticker')):
            self.api.send(uid,'نوع الرسالة غير مدعوم | Unsupported message type.')
            return
        tid,category=self.store.ticket(uid)
        head=self.api.send(self.owner,f'📩 Ticket #{tid}\n{CATEGORIES[category]}\nUser ID: {uid}\nReply to this message or the copied message. /close {tid}')
        self.store.route(head['message_id'],tid)
        try:
            copied=self.api.copy(self.owner,uid,msg['message_id'])
            self.store.route(copied['message_id'],tid)
        except APIError:
            self.api.send(uid,'تعذر إرسال الرسالة للدعم. حاول مرة أخرى. | Delivery failed. Try again.')
            return
        self.api.send(uid,f'✅ تم استلام رسالتك | Received. Ticket #{tid}')
    def admin(self,msg,cmd,arg):
        if cmd in ('/start','/help'):
            self.api.send(self.owner,'Elle Connect Admin\nReply directly to a ticket message to respond privately.\n/stats\n/close TICKET\n/block USER_ID\n/unblock USER_ID')
            return
        if cmd=='/stats':
            total,opened,users=self.store.stats()
            self.api.send(self.owner,f'Tickets: {total}\nOpen: {opened or 0}\nUsers: {users}')
            return
        if cmd in ('/block','/unblock'):
            if arg.isdigit() and int(arg)>0 and int(arg)!=self.owner:
                self.store.block(int(arg),cmd=='/block')
                self.api.send(self.owner,'Updated.')
            else: self.api.send(self.owner,'Use /block USER_ID or /unblock USER_ID')
            return
        if cmd=='/close':
            row=self.store.by_id(int(arg)) if arg.isdigit() else None
            if not row or row[2] is not None:
                self.api.send(self.owner,'Ticket not open.')
                return
            self.store.close(row[0])
            self.store.choose(row[1],None)
            try: self.api.send(row[1],f'Ticket #{row[0]} closed | تم إغلاق الطلب.')
            except APIError: pass
            self.api.send(self.owner,'Closed.')
            return
        if cmd.startswith('/'): return
        reply=msg.get('reply_to_message',{}).get('message_id')
        row=self.store.lookup(reply) if reply else None
        if not row or row[2] is not None:
            self.api.send(self.owner,'Reply to an open ticket message to send a response.')
            return
        user=self.store.user(row[1])
        if not user or user[1]: return
        try:
            self.api.copy(row[1],self.owner,msg['message_id'])
            self.store.route(msg['message_id'],row[0])
            self.api.send(self.owner,f'✅ Delivered | Ticket #{row[0]}')
        except APIError:
            self.api.send(self.owner,'Delivery failed. The user may have blocked the bot.')

def main():
    logging.basicConfig(level=logging.INFO,format='%(levelname)s:%(message)s')
    token=os.getenv('CONNECT_BOT_TOKEN','')
    owner=int(os.getenv('OWNER_ID','0'))
    if not token or owner<=0: raise SystemExit('Configure CONNECT_BOT_TOKEN and OWNER_ID')
    path=Path(os.getenv('DATA_DIR','/data'))
    path.mkdir(parents=True,exist_ok=True)
    dbpath=path/'connect.sqlite3'
    storage=None
    if os.getenv('CONNECT_S3_BUCKET'):
        storage=BucketStorage()
        storage.restore(dbpath)
    elif os.getenv('REQUIRE_BUCKET','0')=='1':
        raise SystemExit('Configure persistent bucket before starting')
    store=Store(dbpath)
    if storage: storage.save(store,dbpath)
    api=API(token)
    me=api.call('getMe')
    if not me.get('is_bot') or me.get('username','').lower()!='elleconnectbot':
        raise SystemExit('Token does not match @ElleConnectBot')
    api.call('deleteWebhook',drop_pending_updates=False)
    desk=Desk(api,store,owner)
    logging.info('Elle Connect started: @%s',me['username'])
    while True:
        try:
            updates=api.call('getUpdates',offset=store.offset(),timeout=30,allowed_updates=['message','callback_query'])
            for update in updates:
                try: desk.handle(update)
                except Exception as e: logging.warning('Update failed: %s',type(e).__name__)
                store.save_offset(update['update_id']+1)
                if storage:
                    while True:
                        try:
                            storage.save(store,dbpath)
                            break
                        except Exception as exc:
                            logging.warning('Snapshot unavailable (%s); polling paused',type(exc).__name__)
                            time.sleep(15)
        except APIError:
            logging.warning('Polling unavailable; retrying')
            time.sleep(5)

if __name__=='__main__': main()
