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
    def guide(self,uid,topic=None):
        t=lambda ar,en:self.tr(uid,ar,en)
        sections={
            'start':('🚀 البدء وإضافة القنوات','🚀 Getting started',
                '١. افتح قناتك ← إدارة القناة ← المشرفون.\n٢. أضف @ElleGuardianBot مشرفاً.\n٣. من البوت اختر إضافة قناة وأرسل اسمها @username أو رقمها -100…\n٤. افتح قنواتي واختر القناة. الربط متاح للمالك فقط.',
                '1. Open your channel → Manage channel → Administrators.\n2. Add @ElleGuardianBot as an admin.\n3. In the bot, tap Add channel and send @username or its -100… ID.\n4. Open My channels and choose it. Only the owner can link.', 'link'),
            'permissions':('🛡️ صلاحيات الحماية','🛡️ Permissions',
                'امنح البوت صفة مشرف. للمراقبة لا يحتاج صلاحيات النشر أو حذف المنشورات أو ترقية المشرفين. لحظر المغادرين امنحه صلاحية حظر المستخدمين. استخدم أقل صلاحيات ممكنة. فعّل التحقق بخطوتين لحسابك.',
                'Make the bot an administrator. Monitoring does not need posting, deletion or promotion rights. Leaver bans require the ban/restrict users permission. Grant only necessary permissions and enable two-step verification on your own account.', 'channels'),
            'leavers':('🚪 حظر المغادرين','🚪 Leaver protection',
                'قنواتي ← اختر القناة ← حظر المغادرين.\n👤 يدوي: يصلك إشعار مع حظر أو تجاهل. الطلب صالح ٢٤ ساعة.\n⚡ تلقائي: يمنع المغادر طوعاً من العودة بعد تأكيدك تفعيل الوضع.\n🔕 إيقاف: لا حظر جديد.\nالمشرفون والبوتات مستثنون. لا أثر رجعي. أبلغ أعضاء القناة قبل تفعيل الحظر التلقائي.',
                'My channels → choose channel → Leaver protection.\n👤 Manual: Ban or Ignore each alert within 24 hours.\n⚡ Automatic: voluntarily departing members are banned after you confirm the mode.\n🔕 Off: no new bans.\nAdmins and bots are excluded. No retroactive bans. Inform members before enabling automatic mode.', 'channels'),
            'links':('🔗 مراقبة الروابط','🔗 Link monitoring',
                'قنواتي ← اختر القناة ← مراقبة الروابط ← تفعيل.\nاعتمد النطاقات التي تثق بها مثل example.com. سيصلك تنبيه عند ظهور نطاق غير معتمد. التنبيه ليس إثباتاً أن الرابط ضار، ولا يحذفه البوت.',
                'My channels → select channel → Link monitoring → Turn on.\nAllow trusted domains such as example.com. Unapproved domains trigger alerts, not a malware verdict or automatic deletion.', 'channels'),
            'posts':('📝 مراقبة المنشورات','📝 Post monitoring',
                'قنواتي ← اختر القناة ← المنشورات ← تفعيل.\nيرسل البوت تنبيهات المنشورات الجديدة والمعدلة. لا يوفر Telegram Bot API إشعاراً عاماً لكل حذف منشور.',
                'My channels → select channel → Posts → Turn on.\nGet new and edited post alerts. Telegram Bot API does not provide a general event for every deleted channel post.', 'channels'),
            'admins':('👮 مراقبة المشرفين','👮 Admin monitoring',
                'تعمل المراقبة بعد الربط. افتح تدقيق المشرفين لرؤية الصلاحيات الحالية. يصلك تنبيه للتغييرات التي يتيحها تليجرام. عند فقدان البوت صفة مشرف تتوقف المراقبة؛ أعد إضافته وربطه.',
                'Monitoring starts when linked. Open Admin audit to review current rights. Alerts cover changes Telegram delivers. If the bot loses admin status, monitoring stops; add and re-link it.', 'channels'),
            'unban':('🔓 رفع الحظر','🔓 Unban',
                'قنواتي ← اختر القناة ← حظر المغادرين ← رفع الحظر. اختر الحساب ثم أكد. تعرض القائمة أحدث الحالات المسجلة. يمكنك أيضاً استخدام /unban CHANNEL_ID USER_ID لحساب من قائمة تليجرام. رفع الحظر لا يعيد العضو تلقائياً.',
                'My channels → select channel → Leaver protection → Unban. Choose an account and confirm. The list shows recent recorded cases. /unban CHANNEL_ID USER_ID works for a recorded case. Unbanning does not automatically rejoin the user.', 'channels'),
            'faq':('❓ الأسئلة الشائعة','❓ FAQ',
                'هل يمنع الاختراق؟ لا، هو للمراقبة والتنبيه وإدارة الحظر الاختياري.\nلماذا لم يصل تنبيه؟ تحقق من الربط والصلاحيات؛ قد لا يتيح تليجرام كل الأحداث.\nهل يدعم عدة قنوات؟ نعم، حتى عشر قنوات لكل مالك.\nهل إيقاف الحماية يرفع الحظر السابق؟ لا.',
                'Does it stop account takeover? No: monitoring, alerts and optional leaver bans.\nMissing alert? Check linking and permissions; Telegram may not deliver every event.\nMultiple channels? Yes, up to ten per owner.\nDoes turning off protection lift existing bans? No.', 'channels'),
            'support':('💬 الدعم الفني','💬 Support',
                'تواصل مع Elle Connect. اذكر المشكلة والخطوات التي اتبعتها ورسالة الخطأ. لا ترسل توكنات أو كلمات مرور أو رموز تحقق.',
                'Contact Elle Connect with the issue, steps taken and error message. Never share tokens, passwords or verification codes.', None)
        }
        if topic not in sections:
            rows=[[button(t(v[0],v[1]),'ui:guide:'+k)] for k,v in sections.items()]
            rows.append([self.home_button(uid)])
            return self.send(uid,t('📘 دليل Elle Guardian\nاختر القسم الذي تحتاجه.','📘 Elle Guardian guide\nChoose a topic.'),rows)
        ar,en,body_ar,body_en,dest=sections[topic]
        rows=[]
        if dest: rows.append([button(t('▶️ انتقل للإعدادات','▶️ Open settings'),'ui:'+dest)])
        else: rows.append([url(t('💬 تواصل مع الدعم','💬 Contact support'),SUPPORT)])
        rows.extend([[button(t('↩️ أقسام الدليل','↩️ Guide topics'),'ui:guide')],[self.home_button(uid)]])
        self.send(uid,t(ar,en)+'\n\n'+t(body_ar,body_en),rows)
    def subscription(self,uid):
        t=lambda ar,en:self.tr(uid,ar,en)
        self.send(uid,t('🔐 للمتابعة، اشترك في القناة الرسمية Elle Bots ثم اضغط تحقق. تتوقف التنبيهات والحظر التلقائي عند تعذر التحقق من عضويتك. خيارات الإيقاف ورفع الحظر تبقى متاحة.','🔐 Join the official Elle Bots channel and tap Verify. Alerts and automatic bans pause if membership cannot be verified. Existing owners can still disable protection and lift bans.'),[
            [url(t('📢 اشترك في القناة','📢 Join channel'),CHANNEL)],
            [button(t('✅ تحقق من الاشتراك','✅ Verify subscription'),'ui:verify')],
            [button(t('📘 دليل الاستخدام','📘 Guide'),'ui:guide'),url(t('💬 الدعم الفني','💬 Support'),SUPPORT)],
            [button(t('⚙️ إدارة الحماية الحالية','⚙️ Existing protection'),'ui:channels')]])
    def home_button(self,uid):
        return button(self.tr(uid,'🏠 الرئيسية','🏠 Home'),'ui:home')
    def channel_button(self,uid,cid):
        return button(self.tr(uid,'↩️ لوحة القناة','↩️ Channel dashboard'),f'ui:channel:{cid}')
    def home(self,uid,edit_mid=None,verified=False):
        self.inputs.pop(uid,None)
        if not self.lang(uid): return self.language(uid)
        if not verified and not self.g.subscribed(uid): return self.subscription(uid)
        t=lambda ar,en:self.tr(uid,ar,en)
        n=sum(bool(row[2]) for row in self.s.channels(uid))
        text=t(f'🛡️ Elle Guardian\nمركز حماية القنوات\n\nالقنوات النشطة: {n}\nاختر الخدمة التي تحتاجها.',f'🛡️ Elle Guardian\nChannel protection center\n\nActive channels: {n}\nChoose a service.')
        rows=[
            [button(t('📢 قنواتي ومجموعاتي','📢 My chats'),'ui:channels'),button(t('➕ إضافة قناة أو مجموعة','➕ Add chat'),'ui:link')],
            [button(t('📘 دليل الاستخدام','📘 How to use'),'ui:guide'),button(t('🌐 اللغة','🌐 Language'),'ui:language')],
            [url(t('💬 الدعم الفني','💬 Support'),SUPPORT),url(t('💜 القناة الرسمية','💜 Official channel'),CHANNEL)]]
        if edit_mid is not None:
            # Replace the subscription prompt rather than leaving obsolete buttons.
            try:
                self.a.call('editMessageText',chat_id=uid,message_id=edit_mid,text=text,reply_markup={'inline_keyboard':rows},link_preview_options={'is_disabled':True})
                return
            except Exception:
                # Even if editing the text fails, try to remove the old keyboard.
                try: self.a.call('editMessageReplyMarkup',chat_id=uid,message_id=edit_mid,reply_markup={'inline_keyboard':[]})
                except Exception: pass
        self.send(uid,text,rows)
    def channels(self,uid):
        t=lambda ar,en:self.tr(uid,ar,en)
        rows=[]
        for cid,title,active in self.s.channels(uid):
            rows.append([button(('🟢 ' if active else '⏸ ')+('👥 ' if self.s.kind(cid) in ('group','supergroup') else '📢 ')+title[:40],f'ui:channel:{cid}')])
        rows.extend([[button(t('➕ إضافة قناة أو مجموعة','➕ Add chat'),'ui:link')],[self.home_button(uid)]])
        self.send(uid,t('📢 قنواتك\nاختر قناة لإدارة الحماية.','📢 Your channels\nSelect a channel to manage protection.'),rows)
    def route_label(self,uid,cid):
        mode,target=self.s.notification_route(cid)
        t=lambda ar,en:self.tr(uid,ar,en)
        if mode=='private':return t('البوت فقط','Bot only')
        dest=(t('المجموعة','Group') if self.s.kind(cid) in ('group','supergroup') else t('القناة','Channel')) if target==cid else t('مجموعة النقاش','Discussion group')
        return dest+t(' + البوت',' + Bot') if mode=='both' else dest+t(' فقط',' only')
    def saved(self,uid,cid,choice,rows=None):
        t=lambda ar,en:self.tr(uid,ar,en)
        if self.g.subscribed(uid):
            self.send(uid,t('✅ تم الاختيار والتحقق بنجاح','✅ Selection saved and verified')+'\n'+choice,rows or [[self.channel_button(uid,cid)]])
        else:
            self.send(uid,t('✅ تم حفظ إعداد الاستعادة. الاشتراك غير متحقق.','✅ Recovery setting saved. Subscription not verified.'),rows or [[self.channel_button(uid,cid)]])
    def notifications(self,uid,cid):
        t=lambda ar,en:self.tr(uid,ar,en)
        mode,_=self.s.notification_route(cid)
        mark=lambda k:'✅ ' if k==mode else ''
        self.send(uid,t('🔔 إعدادات التنبيهات\nأين ترغب باستلام التنبيهات؟\nالحالي: ','🔔 Notification settings\nWhere should alerts be sent?\nCurrent: ')+self.route_label(uid,cid),[
            [button(mark('private')+t('💬 البوت فقط','💬 Bot only'),f'ui:route:{cid}:private')],
            [button(mark('public')+t('📢 القناة / مجموعة النقاش فقط','📢 Channel / discussion group only'),f'ui:route:{cid}:public')],
            [button(mark('both')+t('📨 الاثنين معاً','📨 Both'),f'ui:route:{cid}:both')],
            [self.channel_button(uid,cid)]])
    def route_destination(self,uid,cid,mode):
        t=lambda ar,en:self.tr(uid,ar,en)
        rows=[[button(t('👥 المجموعة المحمية','👥 Protected group') if self.s.kind(cid) in ('group','supergroup') else t('📢 القناة المحمية','📢 Protected channel'),f'ui:dest:{cid}:{mode}:channel')]]
        chat=self.a.call('getChat',chat_id=cid)
        if self.s.kind(cid)=='channel' and chat.get('linked_chat_id'):
            rows.append([button(t('👥 مجموعة النقاش المرتبطة','👥 Linked discussion group'),f'ui:dest:{cid}:{mode}:group')])
        rows.append([button(t('↩️ رجوع','↩️ Back'),f'ui:notifications:{cid}')])
        self.send(uid,t('اختر مكان النشر. الرسائل العامة لن تتضمن أسماء الأعضاء أو أرقام حساباتهم أو أزرار الحظر.','Choose the posting destination. Public alerts omit member names, IDs and ban controls.'),rows)
    def channel(self,uid,cid):
        t=lambda ar,en:self.tr(uid,ar,en)
        r=self.s.channel(cid)
        if not r or r[1]!=uid or not r[3] or not self.g.authorized(cid,uid):
            self.send(uid,t('القناة غير نشطة أو لا تملك صلاحية إدارتها. أعد ربطها.','Channel inactive or unauthorized. Re-link it.'),[[button(t('➕ إعادة الربط','➕ Re-link'),'ui:link')],[self.home_button(uid)]])
            return
        mode=self.s.leaver_mode(cid)[0]
        state={'off':t('متوقف','Off'),'manual':t('يدوي','Manual'),'auto':t('تلقائي','Automatic')}[mode]
        flag=lambda x:t('مفعّل','On') if x else t('متوقف','Off')
        self.send(uid,t(f'🛡️ لوحة التحكم\n{r[2]}\n\n🟢 مراقبة المشرفين: مفعّلة\n🔗 الروابط: {flag(r[4])}\n📝 المنشورات: {flag(r[5])}\n🚪 المغادرون: {state}\n🔔 التنبيهات: {self.route_label(uid,cid)}',f'🛡️ Control panel\n{r[2]}\n\n🟢 Admin monitoring: On\n🔗 Links: {flag(r[4])}\n📝 Posts: {flag(r[5])}\n🚪 Leavers: {state}\n🔔 Alerts: {self.route_label(uid,cid)}'),[
            [button(t('🚪 حظر المغادرين','🚪 Leaver protection'),f'ui:leavers:{cid}')],
            [button(t('🔔 إعدادات التنبيهات','🔔 Notification settings'),f'ui:notifications:{cid}')],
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
            [button(t('🔔 مكان إرسال التنبيهات','🔔 Alert destination'),f'ui:notifications:{cid}')],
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
            'link':t('➕ إضافة قناة\n1. أضف البوت مشرفاً في القناة أو المجموعة.\n2. أرسل @username أو الرقم السالب للقناة أو المجموعة من حساب المالك.','➕ Add channel\n1. Add this bot as a channel or group admin.\n2. Send @username or the negative chat ID from the owner account.'),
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
            if not self.g.subscribed(uid):
                self.subscription(uid)
                return True
            cmd='/link '+text
        else:
            if not self.g.subscribed(uid):
                self.subscription(uid)
                return True
            if not self.g.authorized(cid,uid):
                self.home(uid)
                return True
            if not re.fullmatch(r'[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+',text):
                self.begin(uid,action,cid)
                return True
            self.s.allow(cid,text.lower(),action=='allow')
            self.saved(uid,cid,t('تم تحديث النطاقات المعتمدة.','Approved domains updated.'),[[button(t('↩️ الروابط','↩️ Links'),f'ui:links:{cid}')]])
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
            'unban':t(f'رفع الحظر عن {target}؟',f'Unban {target}?'),
            'unbanall':t(f'🔓 هل تؤكد رفع الحظر عن جميع الحسابات المتاحة من قائمة تليجرام ({len(target) if isinstance(target,tuple) else 0})؟ سيتم التحقق من كل حالة. لن يتغير وضع الحظر التلقائي، ولن يعود الأعضاء تلقائياً.',f'🔓 Unban all accessible Telegram bans ({len(target) if isinstance(target,tuple) else 0})? Each case will be checked. Automatic ban mode will not change, and members will not rejoin automatically.')}
        self.send(uid,prompts[action],[[button(t('✅ تأكيد','✅ Confirm'),f'ui:confirm:{token}'),button(t('❌ إلغاء','❌ Cancel'),f'ui:channel:{cid}')]])
    def admin_kind(self,uid,member):
        u=member.get('user',{})
        if member.get('status')=='creator': return self.tr(uid,'👑 المالك','👑 Owner')
        if u.get('is_bot') is True: return self.tr(uid,'🤖 بوت مشرف','🤖 Bot admin')
        if u.get('is_bot') is False: return self.tr(uid,'👤 مشرف بشري','👤 Human admin')
        return self.tr(uid,'👮 مشرف (نوع غير محدد)','👮 Admin (type unknown)')
    def admin_name(self,member):
        u=member.get('user',{})
        return ('@'+u['username']) if u.get('username') else (' '.join(str(u.get(k,'')) for k in ('first_name','last_name')).strip() or str(u.get('id','?')))
    def admin_audit(self,uid,cid,page=0):
        t=lambda ar,en:self.tr(uid,ar,en)
        admins=self.a.call('getChatAdministrators',chat_id=cid,return_bots=True)
        admins=sorted(admins,key=lambda a:(a.get('status')!='creator',a.get('user',{}).get('is_bot') is True,self.admin_name(a).casefold()))
        human=sum(a.get('user',{}).get('is_bot') is False and a.get('status')!='creator' for a in admins)
        bots=sum(a.get('user',{}).get('is_bot') is True for a in admins)
        pages=max(1,(len(admins)+7)//8);page=max(0,min(page,pages-1))
        rows=[]
        for a in admins[page*8:page*8+8]:
            target=a['user']['id']
            rows.append([button(self.admin_kind(uid,a)+' · '+self.admin_name(a)[:32],f'ui:admin:{cid}:{target}:{page}')])
        nav=[]
        if page>0:nav.append(button('◀️',f'ui:audit:{cid}:{page-1}'))
        if page+1<pages:nav.append(button('▶️',f'ui:audit:{cid}:{page+1}'))
        if nav:rows.append(nav)
        rows.append([self.channel_button(uid,cid)])
        self.send(uid,t(f'👮 تدقيق المشرفين\n\nإجمالي الحسابات: {len(admins)}\nالمشرفون البشريون (دون المالك): {human}\nالبوتات: {bots}\n\nاختر حساباً لعرض صلاحياته.\nصفحة {page+1}/{pages}',f'👮 Administrator audit\n\nTotal accounts: {len(admins)}\nHuman admins (excluding owner): {human}\nBots: {bots}\n\nChoose an account to inspect its permissions.\nPage {page+1}/{pages}'),rows)
    def admin_detail(self,uid,cid,target,page=0):
        t=lambda ar,en:self.tr(uid,ar,en)
        admins=self.a.call('getChatAdministrators',chat_id=cid,return_bots=True)
        a=next((x for x in admins if x.get('user',{}).get('id')==target),None)
        back=[[button(t('↩️ المشرفون','↩️ Administrators'),f'ui:audit:{cid}:{page}')],[self.channel_button(uid,cid)]]
        if not a:return self.send(uid,t('الحساب لم يعد ضمن المشرفين.','Account is no longer an administrator.'),back)
        labels={
            'can_manage_chat':('إدارة القناة','Manage channel'),
            'can_change_info':('تغيير معلومات القناة','Change channel info'),
            'can_post_messages':('نشر المنشورات','Publish posts'),
            'can_edit_messages':('تعديل المنشورات','Edit posts'),
            'can_delete_messages':('حذف المنشورات','Delete posts'),
            'can_invite_users':('دعوة المستخدمين','Invite users'),
            'can_restrict_members':('حظر وتقييد الأعضاء','Ban/restrict members'),
            'can_promote_members':('تعيين وترقية المشرفين','Promote administrators'),
            'can_manage_video_chats':('إدارة محادثات الفيديو والصوت','Manage video/voice chats'),
            'can_manage_voice_chats':('إدارة المحادثات الصوتية','Manage voice chats'),
            'can_post_stories':('نشر القصص','Post stories'),
            'can_edit_stories':('تعديل القصص','Edit stories'),
            'can_delete_stories':('حذف القصص','Delete stories'),
            'can_manage_direct_messages':('إدارة الرسائل المباشرة','Manage direct messages'),
            'can_send_welcome_messages':('إرسال رسائل الترحيب','Send welcome messages'),
            'can_manage_topics':('إدارة المواضيع','Manage topics'),
            'can_pin_messages':('تثبيت الرسائل','Pin messages'),
            'is_anonymous':('إخفاء هوية المشرف','Anonymous admin')}
        sensitive={'can_promote_members','can_change_info','can_delete_messages','can_restrict_members','can_edit_messages','can_manage_direct_messages'}
        granted=[k for k,v in a.items() if v is True and (k.startswith('can_') or k=='is_anonymous')]
        if 'can_manage_video_chats' in granted and 'can_manage_voice_chats' in granted:granted.remove('can_manage_voice_chats')
        fmt=lambda k:t(*labels[k]) if k in labels else t('صلاحية إضافية: ','Additional permission: ')+k
        lines=[('⚠️ ' if k in sensitive else '✅ ')+fmt(k) for k in sorted(granted,key=lambda k:(k not in sensitive,k))]
        header=f'{self.admin_kind(uid,a)}\n{self.admin_name(a)}\nID: {target}'
        if a.get('status')=='creator':
            body=t('مالك القناة يمتلك صلاحيات المالك؛ لا تُعرض جميعها كحقول مستقلة.','The channel owner has owner privileges; not all are returned as separate fields.')
        else:
            body='\n'.join(lines) or t('لا توجد صلاحيات إضافية معروضة.','No additional permissions returned.')
        if any(k in sensitive for k in granted):
            body+='\n\n'+t('⚠️ صلاحيات حساسة: راجع الحاجة إليها. لا يعني ذلك أن الحساب خطر.','⚠️ Sensitive privileges: review whether needed. This does not mean the account is unsafe.')
        self.send(uid,header+'\n\n'+body,back)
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
        if action=='link':
            if not self.g.subscribed(uid): return self.subscription(uid)
            return self.begin(uid,'link')
        if action=='guide': return self.guide(uid,parts[2] if len(parts)==3 else None)
        if action=='verify':
            if self.g.subscribed(uid):
                return self.home(uid,edit_mid=cb.get('message',{}).get('message_id'),verified=True)
            return self.send(uid,t('لم يتم التحقق بعد. تأكد من اشتراكك ثم اضغط تحقق مرة أخرى في الرسالة السابقة.','Not verified yet. Join the channel and tap Verify again on the previous message.'))
        if action=='confirm':
            record=self.confirmations.pop(uid,None)
            if not record or len(parts)!=3 or record[0]!=parts[2] or time.time()>record[4]:
                return self.send(uid,t('انتهت صلاحية التأكيد.','Confirmation expired.'),[[self.home_button(uid)]])
            _,cid,kind,target,_=record
            if not self.g.authorized(cid,uid): return self.home(uid)
            if kind=='auto' and not self.g.subscribed(uid): return self.subscription(uid)
            if kind=='auto':
                if not self.g.can_ban(cid): return self.send(uid,t('امنح البوت صلاحية حظر المستخدمين.','Grant the bot ban permission.'),[[self.channel_button(uid,cid)]])
                self.s.set_leaver_mode(cid,'auto')
                self.saved(uid,cid,t('⚡ الحظر التلقائي مفعّل.','⚡ Automatic ban enabled.'))
                return self.leavers(uid,cid)
            if kind=='unlink':
                self.s.disable(cid)
                self.saved(uid,cid,t('تم إيقاف المراقبة.','Monitoring disabled.'),[[button(t('📢 قنواتي','📢 My channels'),'ui:channels')]])
                return self.channels(uid)
            if kind=='unbanall':
                if self.g.start_unban_all(cid,uid,target):
                    return self.send(uid,t(f'✅ تم التأكيد. بدأ رفع الحظر عن {len(target)} حساب من قائمة تليجرام.',f'✅ Confirmed. Processing {len(target)} Telegram bans.'),[[button(t('⏹ إيقاف العملية','⏹ Stop operation'),f'ui:unbanstop:{cid}')],[self.channel_button(uid,cid)]])
                return self.send(uid,t('تعذر البدء. تحقق من الصلاحيات أو وجود عملية جارية.','Unable to start. Check permissions or an existing job.'),[[self.channel_button(uid,cid)]])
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
        if action not in ('leavers','bans','unban','unbanall','unbanstop','unlink','mode','toggle','links','posts') and not self.g.subscribed(uid): return self.subscription(uid)
        if action=='notifications':return self.notifications(uid,cid)
        if action=='route' and len(parts)==4 and parts[3] in ('private','public','both'):
            mode=parts[3]
            if mode=='private':
                self.s.set_notification_route(cid,mode)
                self.saved(uid,cid,self.route_label(uid,cid))
                return self.notifications(uid,cid)
            return self.route_destination(uid,cid,mode)
        if action=='dest' and len(parts)==5 and parts[3] in ('public','both') and parts[4] in ('channel','group'):
            target=cid if parts[4]=='channel' else self.a.call('getChat',chat_id=cid).get('linked_chat_id')
            if not target or not self.g.public_target(cid,uid,target):
                return self.send(uid,t('⚠️ تعذر التحقق من صلاحية النشر. امنح البوت صلاحية النشر في القناة أو أضفه مشرفاً في مجموعة النقاش المرتبطة. لم يتم تغيير الإعداد.','⚠️ Posting permission could not be verified. Grant the bot channel posting permission or add it as an admin in the linked discussion group. Setting unchanged.'),[[button(t('↩️ حاول مجدداً','↩️ Try again'),f'ui:notifications:{cid}')]])
            self.s.set_notification_route(cid,parts[3],target)
            self.saved(uid,cid,self.route_label(uid,cid))
            return self.notifications(uid,cid)
        if action=='leavers': return self.leavers(uid,cid)
        if action=='mode' and len(parts)==4:
            mode=parts[3]
            if mode not in ('auto','manual','off'):return self.leavers(uid,cid)
            if mode!='off' and not self.g.subscribed(uid):return self.subscription(uid)
            if mode!='off' and not self.g.can_ban(cid):
                return self.send(uid,t('امنح البوت صلاحية حظر المستخدمين.','Grant the bot ban permission.'),[[self.channel_button(uid,cid)]])
            if mode=='auto':return self.confirm(uid,cid,'auto')
            self.s.set_leaver_mode(cid,mode)
            self.saved(uid,cid,t('👤 تم تفعيل الحظر اليدوي.' if mode=='manual' else '🔕 تم إيقاف حظر المغادرين.','👤 Manual ban enabled.' if mode=='manual' else '🔕 Leaver bans disabled.'))
            return self.leavers(uid,cid)
        if action=='pending':
            rows=[]
            for target,stamp in self.s.pending_departures(cid):
                rows.append([button(t(f'🚫 حظر {target}',f'🚫 Ban {target}'),f'lb:{cid}:{target}:{stamp}'),button(t('تجاهل','Ignore'),f'li:{cid}:{target}:{stamp}')])
            rows.append([button(t('↩️ المغادرون','↩️ Leavers'),f'ui:leavers:{cid}')])
            return self.send(uid,t('📋 طلبات المراجعة (24 ساعة)','📋 Pending review (24 hours)'),rows)
        if action=='bans':
            records=self.s.recorded_bans(cid)
            rows=[]
            if cid in self.g.unban_jobs:
                rows.append([button(t('⏹ إيقاف رفع الحظر الجماعي','⏹ Stop bulk unban'),f'ui:unbanstop:{cid}')])
            elif self.s.kind(cid)!='group':
                rows.append([button(t('🔓 رفع الحظر عن الجميع (قائمة تليجرام)','🔓 Unban all (Telegram list)'),f'ui:unbanall:{cid}')])
            rows.extend([[button(t(f'🔓 {target}',f'🔓 {target}'),f'ui:unban:{cid}:{target}')] for target,_,_ in records[:25]])
            rows.append([button(t('↩️ المغادرون','↩️ Leavers'),f'ui:leavers:{cid}')])
            return self.send(uid,t(f'🔓 حالات الحظر المسجلة: {len(records)}\nالقائمة تعرض أحدث 25 حالة مسجلة؛ زر الجميع يجلب قائمة الحظر الفعلية من تليجرام.',f'🔓 Recorded bans: {len(records)}\nList shows latest 25 recorded cases; Unban all fetches the live ban list from Telegram.'),rows)
        if action=='unbanall':
            if self.s.kind(cid)=='group':
                return self.send(uid,t('رفع الحظر الجماعي متاح للقنوات والمجموعات الفائقة فقط.','Bulk unban supports channels and supergroups only.'),[[self.channel_button(uid,cid)]])
            if not self.g.can_ban(cid):
                return self.send(uid,t('امنح البوت صلاحية رفع الحظر.','Grant the bot unban permission.'),[[self.channel_button(uid,cid)]])
            if cid in self.g.unban_jobs:
                return self.send(uid,t('توجد عملية جارية.','A job is already running.'),[[self.channel_button(uid,cid)]])
            self.send(uid,t('🔎 يتم جلب قائمة المحظورين الحالية من تليجرام.','🔎 Retrieving current banned users from Telegram.'))
            try: ids,total=self.g.live_bans(cid,uid)
            except Exception:
                return self.send(uid,t('⚠️ تعذر جلب قائمة تليجرام. لم يتم رفع أي حظر. تحقق من صلاحيات البوت وحاول مجدداً.','⚠️ Could not retrieve Telegram list. No bans were lifted. Check bot permissions and retry.'),[[button(t('إعادة المحاولة','Retry'),f'ui:unbanall:{cid}')],[self.channel_button(uid,cid)]])
            if not ids:
                return self.send(uid,t(f'المحظورون وفق تليجرام: {total}. لا توجد حسابات قابلة للمعالجة في القائمة المتاحة.',f'Banned according to Telegram: {total}. No processable accounts in the accessible list.'),[[self.channel_button(uid,cid)]])
            records=tuple((target,0,'live') for target in ids)
            if len(ids)<total:
                self.send(uid,t(f'⚠️ تليجرام أعلن {total} حالة وأتاح {len(ids)} حساباً فقط. سيتم معالجة المتاح.',f'⚠️ Telegram reports {total} bans but returned {len(ids)} users. Only accessible users will be processed.'))
            return self.confirm(uid,cid,'unbanall',records)
        if action=='unbanstop':
            job=self.g.unban_jobs.get(cid)
            if job and job['uid']==uid:
                self.g.finish_unban_all(cid,t('تم إيقاف العملية بطلبك.','Stopped at your request.'))
            return self.leavers(uid,cid)
        if action=='unban' and len(parts)==4:
            target=int(parts[3])
            d=self.s.departure(cid,target)
            if d and d[1] in ('banned','attempted'):return self.confirm(uid,cid,'unban',target)
            return self.leavers(uid,cid)
        if action=='links':return self.links(uid,cid)
        if action in ('allow','deny'):return self.begin(uid,action,cid)
        if action=='posts':
            if self.s.kind(cid)!='channel': return self.send(uid,t('تنبيهات المنشورات للقنوات فقط. للمجموعات تتوفر مراقبة الروابط والمشرفين والمغادرين.','Post alerts are channel-only. Groups support link, admin and departure monitoring.'),[[self.channel_button(uid,cid)]])
            r=self.s.channel(cid)
            return self.send(uid,t('📝 تنبيهات المنشورات الجديدة والمعدلة.','📝 New and edited post alerts.'),[[button(t('🔕 إيقاف','🔕 Turn off') if r[5] else t('🔔 تفعيل','🔔 Turn on'),f'ui:toggle:{cid}:posts')],[self.channel_button(uid,cid)]])
        if action=='toggle' and len(parts)==4 and parts[3] in ('links','posts'):
            key=parts[3]
            if key=='posts' and self.s.kind(cid)!='channel':return self.channel(uid,cid)
            r=self.s.channel(cid)
            on=not r[4 if key=='links' else 5]
            if on and not self.g.subscribed(uid):return self.subscription(uid)
            self.s.mode(cid,key,on)
            self.saved(uid,cid,t('تم تفعيل التنبيه.' if on else 'تم إيقاف التنبيه.','Alerts enabled.' if on else 'Alerts disabled.'))
            return self.channel(uid,cid)
        if action=='audit': return self.admin_audit(uid,cid,int(parts[3]) if len(parts)==4 else 0)
        if action=='admin' and len(parts)==5: return self.admin_detail(uid,cid,int(parts[3]),int(parts[4]))
        if action=='status':
            n=self.a.call('getChatMemberCount',chat_id=cid)
            ban=self.g.can_ban(cid)
            return self.send(uid,t(f'📊 حالة الحماية\nعدد الأعضاء: {n}\nالمراقبة: نشطة\nصلاحية الحظر: {"متاحة" if ban else "غير متاحة"}',f'📊 Protection status\nMembers: {n}\nMonitoring: Active\nBan permission: {"Available" if ban else "Not available"}'),[[self.channel_button(uid,cid)]])
        if action=='unlink':return self.confirm(uid,cid,'unlink')
        return self.channel(uid,cid)
