"""Localized inline-keyboard dashboard for Guardian; existing commands remain available."""
import time
import secrets
import re

SUPPORT='https://t.me/ElleConnectBot'
CHANNEL='https://t.me/elle_msz8'
def button(text,data): return {'text':text,'callback_data':data}
def url(text,link): return {'text':text,'url':link}

class Dashboard:
    def __init__(self,guardian):
        self.g=guardian
        self.s=guardian.store
        self.a=guardian.api
        self.inputs={}
        self.confirmations={}
    def lang(self,uid):
        row=self.s.db.execute('SELECT value FROM settings WHERE key=?',(f'language:{uid}',)).fetchone()
        return row[0] if row and row[0] in ('ar','en') else None
    def tr(self,uid,ar,en):
        return en if self.lang(uid)=='en' else ar
    def language(self,uid):
        self.send(uid,'🌐 اختر لغتك | Choose your language',[[button('🇾🇪 العربية','ui:lang:ar'),button('🇬🇧 English','ui:lang:en')]])
    def send(self,uid,text,rows=None):
        kw={'link_preview_options':{'is_disabled':True}}
        if rows: kw['reply_markup']={'inline_keyboard':rows}
        self.a.send(uid,text,**kw)
    def home_button(self,uid):
        return button(self.tr(uid,'🏠 الرئيسية','🏠 Home'),'ui:home')
    def channel_button(self,uid,cid):
        return button(self.tr(uid,'↩️ لوحة القناة','↩️ Channel dashboard'),f'ui:channel:{cid}')
    def home(self,uid):
        self.inputs.pop(uid,None)
        if not self.lang(uid): return self.language(uid)
        t=lambda ar,en:self.tr(uid,ar,en)
        n=sum(bool(row[2]) for row in self.s.channels(uid))
        self.send(uid,t(f'🛡️ Elle Guardian\nمركز حماية القنوات\n\nالقنوات النشطة: {n}\nاختر الخدمة التي تحتاجها.',f'🛡️ Elle Guardian\nChannel protection center\n\nActive channels: {n}\nChoose a service.'),[
            [button(t('📢 قنواتي','📢 My channels'),'ui:channels'),button(t('➕ إضافة قناة','➕ Add channel'),'ui:link')],
            [button(t('📘 دليل الاستخدام','📘 How to use'),'ui:guide'),button(t('🌐 اللغة','🌐 Language'),'ui:language')],
            [url(t('💬 الدعم الفني','💬 Support'),SUPPORT),url(t('💜 القناة الرسمية','💜 Official channel'),CHANNEL)]])
    def channels(self,uid):
        t=lambda ar,en:self.tr(uid,ar,en)
        rows=[]
        for cid,title,active in self.s.channels(uid):
            rows.append([button(('🟢 ' if active else '⏸ ') + title[:45],f'ui:channel:{cid}')])
        rows.extend([[button(t('➕ إضافة قناة','➕ Add channel'),'ui:link')],[self.home_button(uid)]])
        self.send(uid,t('📢 قنواتك\nاختر قناة لإدارة الحماية.','📢 Your channels\nSelect a channel to manage protection.'),rows)
    def channel(self,uid,cid):
        t=lambda ar,en:self.tr(uid,ar,en)
        r=self.s.channel(cid)
        if not r or r[1]!=uid or not r[3] or not self.g.authorized(cid,uid):
            self.send(uid,t('القناة غير نشطة أو لا تملك صلاحية إدارتها. أعد ربطها.','Channel inactive or unauthorized. Re-link it.'),[[button(t('➕ إعادة الربط','➕ Re-link'),'ui:link')],[self.home_button(uid)]])
            return
        mode=self.s.leaver_mode(cid)[0]
        state={'off':t('متوقف','Off'),'manual':t('يدوي','Manual'),'auto':t('تلقائي','Automatic')}[mode]
        flag=lambda x:t('مفعّل','On') if x else t('متوقف','Off')
        self.send(uid,t(f'🛡️ لوحة التحكم\n{r[2]}\n\n🟢 مراقبة المشرفين: مفعّلة\n🔗 الروابط: {flag(r[4])}\n📝 المنشورات: {flag(r[5])}\n🚪 المغادرون: {state}',f'🛡️ Control panel\n{r[2]}\n\n🟢 Admin monitoring: On\n🔗 Links: {flag(r[4])}\n📝 Posts: {flag(r[5])}\n🚪 Leavers: {state}'),[
            [button(t('🚪 حظر المغادرين','🚪 Leaver protection'),f'ui:leavers:{cid}')],
            [button(t('🔗 مراقبة الروابط','🔗 Link monitoring'),f'ui:links:{cid}'),button(t('📝 المنشورات','📝 Posts'),f'ui:posts:{cid}')],
            [button(t('👮 تدقيق المشرفين','👮 Admin audit'),f'ui:audit:{cid}'),button(t('📊 حالة الحماية','📊 Status'),f'ui:status:{cid}')],
            [button(t('⏸ إيقاف الربط','⏸ Unlink'),f'ui:unlink:{cid}'),button(t('📢 قنواتي','📢 My channels'),'ui:channels')],
            [self.home_button(uid)]])
    def leavers(self,uid,cid):
        t=lambda ar,en:self.tr(uid,ar,en)
        mode=self.s.leaver_mode(cid)[0]
        mark=lambda k:'✅ ' if mode==k else ''
        self.send(uid,t('🚪 حماية المغادرين\nاختر الوضع المناسب. الحظر يمنع العودة حتى رفعه.','🚪 Leaver protection\nChoose a mode. Bans prevent rejoining until lifted.'),[
            [button(mark('manual')+t('👤 يدوي: مراجعة كل مغادرة','👤 Manual: review each departure'),f'ui:mode:{cid}:manual')],
            [button(mark('auto')+t('⚡ تلقائي: حظر المغادر طوعاً','⚡ Auto: ban voluntary leavers'),f'ui:mode:{cid}:auto')],
            [button(mark('off')+t('🔕 إيقاف الحظر','🔕 Turn off'),f'ui:mode:{cid}:off')],
            [button(t('📋 طلبات المراجعة','📋 Pending review'),f'ui:pending:{cid}'),button(t('🔓 رفع الحظر','🔓 Unban'),f'ui:bans:{cid}')],
            [self.channel_button(uid,cid)]])
    def links(self,uid,cid):
        t=lambda ar,en:self.tr(uid,ar,en)
        r=self.s.channel(cid)
        domains=self.s.domains(cid)
        text=t('🔗 مراقبة الروابط\nتنبيه عند ظهور نطاق غير معتمد؛ لا يعني أنه ضار.','🔗 Link monitoring\nAlerts on unapproved domains; not a verdict that they are harmful.')
        text+='\n\n'+t('النطاقات المعتمدة:','Approved domains:')+'\n'+('\n'.join(domains[:30]) or t('لا يوجد','None'))
        self.send(uid,text,[
            [button(t('🔕 إيقاف','🔕 Turn off') if r[4] else t('🔔 تفعيل','🔔 Turn on'),f'ui:toggle:{cid}:links')],
            [button(t('➕ اعتماد نطاق','➕ Allow domain'),f'ui:allow:{cid}'),button(t('➖ إزالة نطاق','➖ Remove domain'),f'ui:deny:{cid}')],
            [self.channel_button(uid,cid)]])
    def begin(self,uid,action,cid=0):
        t=lambda ar,en:self.tr(uid,ar,en)
        self.inputs[uid]=(action,cid,time.time()+300)
        prompts={
            'link':t('➕ إضافة قناة\n1. أضف البوت مشرفاً في القناة.\n2. أرسل @username أو رقم القناة -100… من حساب المالك.','➕ Add channel\n1. Add this bot as a channel admin.\n2. Send @username or -100… channel ID from the owner account.'),
            'allow':t('أرسل النطاق الذي تريد اعتماده، مثل example.com','Send a domain to allow, e.g. example.com'),
            'deny':t('أرسل النطاق الذي تريد إزالته، مثل example.com','Send a domain to remove, e.g. example.com')}
        self.send(uid,prompts[action],[[button(t('❌ إلغاء','❌ Cancel'),'ui:cancel')]])
    def input(self,msg):
        uid=msg.get('from',{}).get('id')
        if uid not in self.inputs: return False
        text=msg.get('text','').strip()
        if text.startswith('/'):
            self.inputs.pop(uid,None)
            return False
        action,cid,expiry=self.inputs.pop(uid)
        t=lambda ar,en:self.tr(uid,ar,en)
        if time.time()>expiry:
            self.send(uid,t('انتهت المهلة. حاول مرة أخرى.','Input expired. Try again.'))
            self.home(uid)
            return True
        if not text or len(text)>255 or any(x.isspace() for x in text):
            self.send(uid,t('صيغة غير صالحة.','Invalid format.'))
            self.begin(uid,action,cid)
            return True
        if action=='link':
            cmd='/link '+text
        else:
            if not self.g.authorized(cid,uid):
                self.home(uid)
                return True
            if not re.fullmatch(r'[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+',text):
                self.begin(uid,action,cid)
                return True
            self.s.allow(cid,text.lower(),action=='allow')
            self.links(uid,cid)
            return True
        fake=dict(msg,text=cmd)
        self.g.handle({'message':fake})
        self.channels(uid)
        return True
    def confirm(self,uid,cid,action,target=0):
        t=lambda ar,en:self.tr(uid,ar,en)
        token=secrets.token_hex(6)
        self.confirmations[uid]=(token,cid,action,target,time.time()+120)
        prompts={
            'auto':t('⚠️ تفعيل الحظر التلقائي يمنع المغادرين طوعاً من العودة حتى رفع الحظر. أبلغ أعضاء القناة بهذه السياسة أولاً. هل تؤكد؟','⚠️ Automatic bans permanently prevent voluntary leavers from rejoining until unbanned. Notify members of this policy first. Confirm?'),
            'unlink':t('إيقاف المراقبة؟ لن يرفع الحظر السابق.','Stop monitoring? Existing bans will remain.'),
            'unban':t(f'رفع الحظر عن {target}؟',f'Unban {target}?')}
        self.send(uid,prompts[action],[[button(t('✅ تأكيد','✅ Confirm'),f'ui:confirm:{token}'),button(t('❌ إلغاء','❌ Cancel'),f'ui:channel:{cid}')]])
    def callback(self,cb):
        uid=cb.get('from',{}).get('id')
        chat=cb.get('message',{}).get('chat',{})
        if chat.get('type')!='private' or chat.get('id')!=uid: return
        t=lambda ar,en:self.tr(uid,ar,en)
        self.a.call('answerCallbackQuery',callback_query_id=cb['id'])
        parts=cb.get('data','').split(':')
        action=parts[1] if len(parts)>1 else ''
        self.inputs.pop(uid,None)
        if action!='confirm': self.confirmations.pop(uid,None)
        if action=='lang' and len(parts)==3 and parts[2] in ('ar','en'):
            with self.s.db:self.s.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(f'language:{uid}',parts[2]))
            return self.home(uid)
        if action=='language': return self.language(uid)
        if action in ('home','cancel'): return self.home(uid)
        if action=='channels': return self.channels(uid)
        if action=='link': return self.begin(uid,'link')
        if action=='guide':
            return self.send(uid,t('📘 أضف البوت مشرفاً، اربط قناتك من حساب المالك ثم اختر الحماية. مراقبة المشرفين تعمل عند الربط. حظر المغادرين اختياري ويحتاج صلاحية حظر المستخدمين. لا يمكن للبوت منع كل اختراقات الحساب أو اكتشاف كل الأحداث.','📘 Add the bot as admin, link from the owner account, then choose your settings. Admin alerts are on after linking. Leaver bans are optional and require ban permission. The bot cannot prevent every account takeover or detect every event.'),[[button(t('➕ إضافة قناة','➕ Add channel'),'ui:link')],[self.home_button(uid)]])
        if action=='confirm':
            record=self.confirmations.pop(uid,None)
            if not record or len(parts)!=3 or record[0]!=parts[2] or time.time()>record[4]:
                return self.send(uid,t('انتهت صلاحية التأكيد.','Confirmation expired.'),[[self.home_button(uid)]])
            _,cid,kind,target,_=record
            if not self.g.authorized(cid,uid): return self.home(uid)
            if kind=='auto':
                if not self.g.can_ban(cid): return self.send(uid,t('امنح البوت صلاحية حظر المستخدمين.','Grant the bot ban permission.'),[[self.channel_button(uid,cid)]])
                self.s.set_leaver_mode(cid,'auto')
                return self.leavers(uid,cid)
            if kind=='unlink':
                self.s.disable(cid)
                return self.channels(uid)
            if kind=='unban':
                d=self.s.departure(cid,target)
                if d and d[1] in ('banned','attempted') and self.g.can_ban(cid):
                    ok=self.a.call('unbanChatMember',chat_id=cid,user_id=target,only_if_banned=True)
                    if ok is True:self.s.departure_state(cid,target,'unbanned')
                    self.send(uid,t('تم رفع الحظر.' if ok is True else 'تعذر رفع الحظر.','Unbanned.' if ok is True else 'Unban failed.'))
                return self.leavers(uid,cid)
            return
        if len(parts)<3:return self.home(uid)
        try: cid=int(parts[2])
        except ValueError:return self.home(uid)
        if action=='channel': return self.channel(uid,cid)
        if not self.g.authorized(cid,uid):
            return self.send(uid,t('غير مصرح.','Unauthorized.'),[[self.home_button(uid)]])
        if action=='leavers': return self.leavers(uid,cid)
        if action=='mode' and len(parts)==4:
            mode=parts[3]
            if mode not in ('auto','manual','off'):return self.leavers(uid,cid)
            if mode!='off' and not self.g.can_ban(cid):
                return self.send(uid,t('امنح البوت صلاحية حظر المستخدمين.','Grant the bot ban permission.'),[[self.channel_button(uid,cid)]])
            if mode=='auto':return self.confirm(uid,cid,'auto')
            self.s.set_leaver_mode(cid,mode)
            return self.leavers(uid,cid)
        if action=='pending':
            rows=[]
            for target,stamp in self.s.pending_departures(cid):
                rows.append([button(t(f'🚫 حظر {target}',f'🚫 Ban {target}'),f'lb:{cid}:{target}:{stamp}'),button(t('تجاهل','Ignore'),f'li:{cid}:{target}:{stamp}')])
            rows.append([button(t('↩️ المغادرون','↩️ Leavers'),f'ui:leavers:{cid}')])
            return self.send(uid,t('📋 طلبات المراجعة (24 ساعة)','📋 Pending review (24 hours)'),rows)
        if action=='bans':
            rows=[[button(t(f'🔓 {target}',f'🔓 {target}'),f'ui:unban:{cid}:{target}')] for (target,) in self.s.db.execute("SELECT uid FROM departures WHERE cid=? AND state IN ('banned','attempted') ORDER BY event_at DESC LIMIT 25",(cid,))]
            rows.append([button(t('↩️ المغادرون','↩️ Leavers'),f'ui:leavers:{cid}')])
            return self.send(uid,t('🔓 أحدث حالات الحظر المسجلة','🔓 Latest recorded bans'),rows)
        if action=='unban' and len(parts)==4:
            target=int(parts[3])
            d=self.s.departure(cid,target)
            if d and d[1] in ('banned','attempted'):return self.confirm(uid,cid,'unban',target)
            return self.leavers(uid,cid)
        if action=='links':return self.links(uid,cid)
        if action in ('allow','deny'):return self.begin(uid,action,cid)
        if action=='posts':
            r=self.s.channel(cid)
            return self.send(uid,t('📝 تنبيهات المنشورات الجديدة والمعدلة.','📝 New and edited post alerts.'),[[button(t('🔕 إيقاف','🔕 Turn off') if r[5] else t('🔔 تفعيل','🔔 Turn on'),f'ui:toggle:{cid}:posts')],[self.channel_button(uid,cid)]])
        if action=='toggle' and len(parts)==4 and parts[3] in ('links','posts'):
            key=parts[3]
            r=self.s.channel(cid)
            self.s.mode(cid,key,not r[4 if key=='links' else 5])
            return self.channel(uid,cid)
        if action=='audit':
            admins=self.a.call('getChatAdministrators',chat_id=cid,return_bots=True)
            lines=[]
            for a in admins:
                u=a['user']; name=u.get('username') or u.get('first_name') or str(u['id'])
                rights=', '.join(k[4:] for k,v in a.items() if k.startswith('can_') and v is True)
                lines.append(f'{name} ({u["id"]})\n{a["status"]}: {rights}')
            out=t('👮 تدقيق المشرفين','👮 Admin audit')+'\n\n'+'\n\n'.join(lines)
            for i in range(0,len(out),3500):self.send(uid,out[i:i+3500],[[self.channel_button(uid,cid)]] if i+3500>=len(out) else None)
            return
        if action=='status':
            n=self.a.call('getChatMemberCount',chat_id=cid)
            ban=self.g.can_ban(cid)
            return self.send(uid,t(f'📊 حالة الحماية\nعدد الأعضاء: {n}\nالمراقبة: نشطة\nصلاحية الحظر: {"متاحة" if ban else "غير متاحة"}',f'📊 Protection status\nMembers: {n}\nMonitoring: Active\nBan permission: {"Available" if ban else "Not available"}'),[[self.channel_button(uid,cid)]])
        if action=='unlink':return self.confirm(uid,cid,'unlink')
        return self.channel(uid,cid)
