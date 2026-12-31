import unittest
from unittest.mock import Mock
from guardian import Store, Guardian, admin_change, post_domains, unapproved, domain

class GuardianTests(unittest.TestCase):
    def setUp(self):
        self.s=Store(':memory:')
        self.a=Mock()
        self.g=Guardian(self.a,self.s,99)
        self.s.register(-10012345,1,'Test channel')
        self.a.call.side_effect=lambda method,**kw: {'status':'administrator' if kw.get('user_id')==99 else 'creator' if kw.get('user_id')==1 else 'member'}
    def tearDown(self):
        self.s.db.close()
    def test_admin_change(self):
        self.assertTrue(admin_change({'status':'member'},{'status':'administrator'}))
        self.assertTrue(admin_change({'status':'administrator','can_promote_members':True},{'status':'administrator'}))
        self.assertFalse(admin_change({'status':'member'},{'status':'left'}))
    def test_domain_boundary(self):
        self.assertEqual(unapproved(['sub.example.com','evil-example.com','example.com.evil.net'],['example.com']),['evil-example.com','example.com.evil.net'])
        self.assertIsNone(domain('javascript://foo'))
    def test_utf16(self):
        msg={'text':'😀 https://example.com','entities':[{'type':'url','offset':3,'length':19}]}
        self.assertEqual(post_domains(msg),['example.com'])
    def test_hidden_link(self):
        self.assertEqual(post_domains({'text':'click','entities':[{'type':'text_link','url':'https://example.net','offset':0,'length':5}]}),['example.net'])
    def test_owner_only(self):
        self.assertTrue(self.g.authorized(-10012345,1))
        self.assertFalse(self.g.authorized(-10012345,2))
    def test_owner_change_stops_alerts(self):
        self.a.call.return_value={}
        self.a.call.side_effect=lambda method,**kw: {'status':'administrator' if kw.get('user_id')==99 else 'member'}
        self.g.notify(self.s.channel(-10012345),'test')
        self.a.send.assert_not_called()
        self.assertFalse(self.s.channel(-10012345)[3])
    def test_post_alert_optin(self):
        u={'channel_post':{'chat':{'id':-10012345},'message_id':5,'text':'test'}}
        self.g.handle(u)
        self.a.send.assert_not_called()
        self.s.mode(-10012345,'posts',True)
        self.g.handle(u)
        self.assertEqual(self.a.send.call_args.args[0],1)
    def test_bot_removed(self):
        self.g.handle({'my_chat_member':{'chat':{'id':-10012345,'type':'channel'},'old_chat_member':{'status':'administrator'},'new_chat_member':{'status':'left'}}})
        self.assertFalse(self.s.channel(-10012345)[3])
        self.a.send.assert_called_once()
    def test_owner_transfer_resets_rules(self):
        self.s.mode(-10012345,'links',True)
        self.s.allow(-10012345,'example.com',True)
        self.s.register(-10012345,2,'New')
        self.assertEqual(self.s.domains(-10012345),[])
        self.assertFalse(self.s.channel(-10012345)[4])


class LeaverTests(unittest.TestCase):
    def setUp(self):
        import time
        self.now=int(time.time())
        self.cid=-10012345
        self.s=Store(':memory:')
        self.s.register(self.cid,1,'Test')
        self.a=Mock()
        self.g=Guardian(self.a,self.s,99)
        self.target_status='left'
        self.restrict=True
        def api(method,**kw):
            if method=='getChat': return {'type':'channel'}
            if method=='getChatMember':
                uid=kw['user_id']
                return {'status':'administrator' if uid==99 else 'creator' if uid==1 else self.target_status,'can_restrict_members':self.restrict,'user':{'id':uid,'is_bot':uid==99}}
            return True
        self.a.call.side_effect=api
    def tearDown(self):
        self.s.db.close()
    def event(self,actor=2,old='member',new='left',stamp=None,target=2):
        return {'chat_member':{'chat':{'id':self.cid,'type':'channel'},'date':self.now if stamp is None else stamp,'from':{'id':actor},'old_chat_member':{'status':old,'user':{'id':target}},'new_chat_member':{'status':new,'user':{'id':target}}}}
    def calls(self,method):
        return [x for x in self.a.call.call_args_list if x.args and x.args[0]==method]
    def mode(self,mode):
        self.s.set_leaver_mode(self.cid,mode)
        self.now=self.s.leaver_mode(self.cid)[1]
    def test_off(self):
        self.g.handle(self.event())
        self.assertEqual(self.calls('banChatMember'),[])
        self.assertIsNone(self.s.departure(self.cid,2))
    def test_auto_and_duplicate(self):
        self.mode('auto')
        self.g.handle(self.event())
        self.g.handle(self.event())
        self.assertEqual(len(self.calls('banChatMember')),1)
        self.assertEqual(self.s.departure(self.cid,2)[1],'banned')
    def test_admin_removal_not_voluntary(self):
        self.mode('auto')
        self.g.handle(self.event(actor=1))
        self.g.handle(self.event(new='kicked'))
        self.assertFalse(self.calls('banChatMember'))
    def test_admin_protection(self):
        self.mode('auto')
        self.g.handle(self.event(old='administrator'))
        self.assertFalse(self.calls('banChatMember'))
    def test_manual_requires_owner_confirmation(self):
        self.mode('manual')
        self.g.handle(self.event())
        self.assertFalse(self.calls('banChatMember'))
        data=f'lb:{self.cid}:2:{self.now}'
        self.g.handle({'callback_query':{'id':'a','from':{'id':3},'message':{'chat':{'id':3,'type':'private'}},'data':data}})
        self.assertFalse(self.calls('banChatMember'))
        self.g.handle({'callback_query':{'id':'b','from':{'id':1},'message':{'chat':{'id':1,'type':'private'}},'data':data}})
        self.assertEqual(len(self.calls('banChatMember')),1)
    def test_rejoined_before_confirmation(self):
        self.mode('manual')
        self.g.handle(self.event())
        self.g.handle(self.event(old='left',new='member',stamp=self.now+1))
        self.assertEqual(self.s.departure(self.cid,2)[1],'rejoined')
        self.assertEqual(self.g.ban_departure(self.cid,1,2,'manual',self.now),'no_pending')
        self.assertFalse(self.calls('banChatMember'))
    def test_permissions_missing(self):
        self.mode('auto')
        self.restrict=False
        self.g.handle(self.event())
        self.assertFalse(self.calls('banChatMember'))
    def test_mode_change_cancels_pending(self):
        self.mode('manual')
        self.g.handle(self.event())
        self.s.set_leaver_mode(self.cid,'off')
        self.assertEqual(self.s.departure(self.cid,2)[1],'cancelled')
    def test_stale_event(self):
        self.mode('auto')
        self.g.handle(self.event(stamp=self.now-600))
        self.assertFalse(self.calls('banChatMember'))


class DashboardTests(LeaverTests):
    def cb(self,data,uid=1):
        self.g.handle({'callback_query':{'id':'ui','from':{'id':uid},'message':{'chat':{'type':'private','id':uid}},'data':data}})
    def test_language_menu(self):
        self.cb('ui:lang:en')
        self.assertEqual(self.g.ui.lang(1),'en')
        self.assertIn('Active channels',self.a.send.call_args.args[1])
    def test_auto_confirmation(self):
        self.cb(f'ui:mode:{self.cid}:auto')
        self.assertEqual(self.s.leaver_mode(self.cid)[0],'off')
        token=self.g.ui.confirmations[1][0]
        self.cb('ui:confirm:'+token,uid=3)
        self.assertEqual(self.s.leaver_mode(self.cid)[0],'off')
        self.cb('ui:confirm:'+token)
        self.assertEqual(self.s.leaver_mode(self.cid)[0],'auto')
    def test_unauthorized_mode(self):
        self.cb(f'ui:mode:{self.cid}:manual',uid=3)
        self.assertEqual(self.s.leaver_mode(self.cid)[0],'off')
    def test_manual_off_toggle(self):
        self.cb(f'ui:mode:{self.cid}:manual')
        self.assertEqual(self.s.leaver_mode(self.cid)[0],'manual')
        self.cb(f'ui:mode:{self.cid}:off')
        self.assertEqual(self.s.leaver_mode(self.cid)[0],'off')
    def test_channel_dashboard(self):
        self.cb(f'ui:channel:{self.cid}')
        rows=self.a.send.call_args.kwargs['reply_markup']['inline_keyboard']
        self.assertTrue(any(b.get('callback_data')==f'ui:leavers:{self.cid}' for row in rows for b in row))
    def test_cancel_auto_confirmation(self):
        self.cb(f'ui:mode:{self.cid}:auto')
        token=self.g.ui.confirmations[1][0]
        self.cb(f'ui:channel:{self.cid}')
        self.cb('ui:confirm:'+token)
        self.assertEqual(self.s.leaver_mode(self.cid)[0],'off')


class GuideSubscriptionTests(DashboardTests):
    def test_guide_sections(self):
        self.cb('ui:guide')
        rows=self.a.send.call_args.kwargs['reply_markup']['inline_keyboard']
        self.assertEqual(sum(b.get('callback_data','').startswith('ui:guide:') for row in rows for b in row),9)
        self.cb('ui:lang:en')
        self.cb('ui:guide:leavers')
        self.assertIn('24 hours',self.a.send.call_args.args[1])
        self.assertIn('Automatic',self.a.send.call_args.args[1])
    def test_subscription_gate_and_recovery(self):
        self.mode('manual')
        def api(method,**kw):
            if method=='getChatMember':
                target=kw['user_id']
                if kw['chat_id'] in ('@elle_msz8',-1003968327856):
                    return {'status':'administrator' if target==99 else 'left'}
                return {'status':'administrator' if target==99 else 'creator' if target==1 else 'left','can_restrict_members':True}
            return True
        self.a.call.side_effect=api
        self.cb('ui:lang:en')
        self.assertIn('Join the official',self.a.send.call_args.args[1])
        self.cb('ui:link')
        self.assertNotIn(1,self.g.ui.inputs)
        self.cb(f'ui:mode:{self.cid}:auto')
        self.assertEqual(self.s.leaver_mode(self.cid)[0],'manual')
        self.cb(f'ui:mode:{self.cid}:off')
        self.assertEqual(self.s.leaver_mode(self.cid)[0],'off')
    def test_official_bot_not_admin(self):
        self.a.call.side_effect=lambda method,**kw: {'status':'member'}
        self.assertFalse(self.g.subscribed(1))


class NavigationAuditTests(GuideSubscriptionTests):
    def test_verify_replaces_subscription_message(self):
        self.cb('ui:lang:en')
        self.a.call.reset_mock()
        self.g.handle({'callback_query':{'id':'v','from':{'id':1},'message':{'chat':{'id':1,'type':'private'},'message_id':42},'data':'ui:verify'}})
        edit=[x for x in self.a.call.call_args_list if x.args[0]=='editMessageText']
        self.assertEqual(len(edit),1)
        self.assertEqual(edit[0].kwargs['message_id'],42)
        rows=edit[0].kwargs['reply_markup']['inline_keyboard']
        self.assertFalse(any(b.get('callback_data')=='ui:verify' or b.get('text')=='📢 Join channel' for row in rows for b in row))
    def test_admin_real_type_and_translation(self):
        self.cb('ui:lang:ar')
        old=self.a.call.side_effect
        admins=[{'status':'administrator','user':{'id':2,'username':'HumanName','is_bot':False},'can_promote_members':True},{'status':'administrator','user':{'id':99,'username':'BotName','is_bot':True},'can_manage_chat':True}]
        self.a.call.side_effect=lambda method,**kw: admins if method=='getChatAdministrators' else old(method,**kw)
        self.cb(f'ui:audit:{self.cid}')
        rows=self.a.send.call_args.kwargs['reply_markup']['inline_keyboard']
        self.assertTrue(any('مشرف بشري' in b['text'] and 'HumanName' in b['text'] for row in rows for b in row))
        self.assertTrue(any('بوت مشرف' in b['text'] and 'BotName' in b['text'] for row in rows for b in row))
        self.cb(f'ui:admin:{self.cid}:2:0')
        self.assertIn('تعيين وترقية المشرفين',self.a.send.call_args.args[1])
        self.assertNotIn('can_promote_members',self.a.send.call_args.args[1])


class NotificationRouteTests(DashboardTests):
    def enable_public_permission(self):
        old=self.a.call.side_effect
        def api(method,**kw):
            if method=='getChatMember':
                r=old(method,**kw)
                return dict(r,can_post_messages=True)
            if method=='getChat':
                return {'type':'channel'}
            return old(method,**kw)
        self.a.call.side_effect=api
    def test_private_only(self):
        self.mode('auto')
        self.g.handle(self.event())
        self.assertEqual([x.args[0] for x in self.a.send.call_args_list],[1])
        self.assertNotIn('User ID:',self.a.send.call_args.args[1])
    def test_public_only_sanitized(self):
        self.enable_public_permission()
        self.s.set_notification_route(self.cid,'public',self.cid)
        self.mode('auto')
        self.g.handle(self.event())
        self.assertEqual([x.args[0] for x in self.a.send.call_args_list],[self.cid])
        self.assertNotIn('reply_markup',self.a.send.call_args.kwargs)
        self.assertNotIn('/unban',self.a.send.call_args.args[1])
    def test_both(self):
        self.enable_public_permission()
        self.s.set_notification_route(self.cid,'both',self.cid)
        self.mode('auto')
        self.g.handle(self.event())
        self.assertEqual([x.args[0] for x in self.a.send.call_args_list],[1,self.cid])
    def test_unsubscribed_auto_pauses(self):
        old=self.a.call.side_effect
        self.a.call.side_effect=lambda method,**kw: {'status':'left'} if method=='getChatMember' and kw.get('chat_id')=='@elle_msz8' and kw.get('user_id')==1 else old(method,**kw)
        self.mode('auto')
        self.g.handle(self.event())
        self.assertFalse(self.calls('banChatMember'))
        self.a.send.assert_not_called()
    def test_public_destination_requires_permission(self):
        self.cb(f'ui:dest:{self.cid}:both:channel')
        self.assertEqual(self.s.notification_route(self.cid),('private',None))
        self.enable_public_permission()
        self.cb(f'ui:dest:{self.cid}:both:channel')
        self.assertEqual(self.s.notification_route(self.cid),('both',self.cid))
        self.assertTrue(any('تم الاختيار والتحقق' in x.args[1] for x in self.a.send.call_args_list))
    def test_guardian_post_not_echoed(self):
        self.enable_public_permission()
        self.s.set_notification_route(self.cid,'public',self.cid)
        self.s.mode(self.cid,'posts',True)
        self.g.handle({'channel_post':{'chat':{'id':self.cid},'message_id':5,'text':'🛡️ Elle Guardian\n\nTest'}})
        self.a.send.assert_not_called()


class GroupSupportTests(NotificationRouteTests):
    def test_group_leaver(self):
        self.mode('auto')
        self.s.set_setting_kind(self.cid,'supergroup')
        event=self.event()
        event['chat_member']['chat']['type']='supergroup'
        self.g.handle(event)
        self.assertEqual(len(self.calls('banChatMember')),1)
    def test_group_link_alert(self):
        self.s.set_setting_kind(self.cid,'supergroup')
        self.s.mode(self.cid,'links',True)
        self.g.handle({'message':{'chat':{'id':self.cid,'type':'supergroup'},'message_id':5,'text':'https://example.com','entities':[{'type':'url','offset':0,'length':19}],'from':{'id':2,'is_bot':False}}})
        self.a.send.assert_called_once()
    def test_group_chat_not_post_alert(self):
        self.s.set_setting_kind(self.cid,'supergroup')
        self.s.mode(self.cid,'posts',True)
        self.g.handle({'message':{'chat':{'id':self.cid,'type':'supergroup'},'message_id':5,'text':'hello','from':{'id':2,'is_bot':False}}})
        self.a.send.assert_not_called()
    def test_group_public_destination(self):
        self.s.set_setting_kind(self.cid,'supergroup')
        old=self.a.call.side_effect
        self.a.call.side_effect=lambda method,**kw: {'type':'supergroup'} if method=='getChat' else old(method,**kw)
        self.assertTrue(self.g.public_target(self.cid,1,self.cid))


class BulkUnbanTests(DashboardTests):
    def seed(self,n=35):
        for target in range(100,100+n):
            self.s.record_departure(self.cid,target,self.now)
            self.s.departure_state(self.cid,target,'banned')
        self.target_status='kicked'
    def test_all_records_one_confirmation(self):
        from unittest.mock import patch
        self.seed()
        from unittest.mock import Mock
        self.g.live_bans=Mock(side_effect=[(tuple(range(100,135)),35),((),0)])
        self.cb(f'ui:bans:{self.cid}')
        self.assertTrue(any(b.get('callback_data')==f'ui:unbanall:{self.cid}' for row in self.a.send.call_args.kwargs['reply_markup']['inline_keyboard'] for b in row))
        self.cb(f'ui:unbanall:{self.cid}')
        self.assertFalse(self.calls('unbanChatMember'))
        token=self.g.ui.confirmations[1][0]
        self.cb('ui:confirm:'+token,uid=3)
        self.assertFalse(self.g.unban_jobs)
        self.cb('ui:confirm:'+token)
        self.assertEqual(len(self.g.unban_jobs[self.cid]['records']),35)
        with patch('guardian.time.sleep'):
            while self.g.unban_jobs:self.g.step_unban_all(self.cid)
        self.assertEqual(len(self.calls('unbanChatMember')),35)
        self.assertTrue(all(x.kwargs['only_if_banned'] for x in self.calls('unbanChatMember')))
        self.assertFalse(self.s.recorded_bans(self.cid))
    def test_scope_current_member_and_other_channel(self):
        from unittest.mock import patch
        self.seed(2)
        other=-10055555
        self.s.register(other,1,'Other')
        self.s.record_departure(other,100,self.now)
        self.s.departure_state(other,100,'banned')
        old=self.a.call.side_effect
        self.a.call.side_effect=lambda method,**kw: {'status':'member'} if method=='getChatMember' and kw.get('user_id')==101 else old(method,**kw)
        self.assertTrue(self.g.start_unban_all(self.cid,1,self.s.recorded_bans(self.cid)))
        with patch('guardian.time.sleep'):
            self.g.step_unban_all(self.cid)
        calls=self.calls('unbanChatMember')
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0].kwargs['user_id'],100)
        self.assertEqual(calls[0].kwargs['chat_id'],self.cid)
        self.assertEqual(self.s.departure(other,100)[1],'banned')
    def test_permission_recheck(self):
        self.seed(2)
        self.assertTrue(self.g.start_unban_all(self.cid,1,self.s.recorded_bans(self.cid)))
        self.restrict=False
        self.g.step_unban_all(self.cid)
        self.assertFalse(self.calls('unbanChatMember'))
        self.assertFalse(self.g.unban_jobs)
        self.assertEqual(len(self.s.recorded_bans(self.cid)),2)
    def test_cancel_bulk_job(self):
        self.seed(2)
        self.assertTrue(self.g.start_unban_all(self.cid,1,self.s.recorded_bans(self.cid)))
        self.cb(f'ui:unbanstop:{self.cid}')
        self.assertFalse(self.g.unban_jobs)
        self.assertFalse(self.calls('unbanChatMember'))


class LiveBanListTests(DashboardTests):
    def test_unban_external_cases_without_local_records(self):
        from unittest.mock import Mock,patch
        self.target_status='kicked'
        self.g.live_bans=Mock(side_effect=[((801,802,803),3),((),0)])
        self.cb(f'ui:unbanall:{self.cid}')
        self.assertFalse(self.calls('unbanChatMember'))
        token=self.g.ui.confirmations[1][0]
        self.cb('ui:confirm:'+token)
        self.assertEqual(len(self.g.unban_jobs[self.cid]['records']),3)
        with patch('guardian.time.sleep'):
            self.g.step_unban_all(self.cid)
        self.assertEqual({x.kwargs['user_id'] for x in self.calls('unbanChatMember')},{801,802,803})
        self.assertTrue(all(x.kwargs['only_if_banned'] for x in self.calls('unbanChatMember')))
        self.assertEqual(self.g.live_bans.call_count,2)
    def test_discovery_failure_does_not_fall_back_to_records(self):
        from unittest.mock import Mock
        from guardian import APIError
        self.g.live_bans=Mock(side_effect=APIError('unavailable'))
        self.cb(f'ui:unbanall:{self.cid}')
        self.assertNotIn(1,self.g.ui.confirmations)
        self.assertFalse(self.calls('unbanChatMember'))
    def test_partial_live_list(self):
        from unittest.mock import Mock
        self.g.live_bans=Mock(return_value=((801,),3))
        self.cb(f'ui:unbanall:{self.cid}')
        self.assertEqual(self.g.ui.confirmations[1][3],((801,0,'live'),))
        self.assertTrue(any('3' in x.args[1] and '1' in x.args[1] for x in self.a.send.call_args_list))


class NativeUnbanTests(DashboardTests):
    def test_native_unban_checks_current_rights_and_keeps_active_members(self):
        import asyncio
        from datetime import datetime,timezone
        from types import SimpleNamespace
        from unittest.mock import AsyncMock,Mock,patch
        from telethon import types,functions
        now=datetime.now(timezone.utc)
        peer=types.InputPeerChannel(1234567,123)
        users={801:types.InputPeerUser(801,456),802:types.InputPeerUser(802,789)}
        banned=types.ChannelParticipantBanned(peer=types.PeerUser(801),kicked_by=1,date=now,banned_rights=types.ChatBannedRights(until_date=None,view_messages=True),left=True)
        member=types.ChannelParticipant(user_id=802,date=now)
        client=AsyncMock()
        client.get_me.return_value=SimpleNamespace(bot=True,id=self.g.bot_id)
        async def request(req):
            if isinstance(req,functions.channels.GetParticipantRequest):
                return SimpleNamespace(participant=banned if req.participant.user_id==801 else member)
            if isinstance(req,functions.channels.EditBannedRequest):
                return True
            raise AssertionError(type(req).__name__)
        client.side_effect=request
        job={'uid':1,'records':((801,0,'live'),(802,0,'live')),'index':0,'ok':0,'skip':0,'failed':0,'peers':users,'channel_peer':peer,'retry_at':0}
        with patch('telethon.TelegramClient',return_value=client),patch.dict('os.environ',{'API_ID':'123','API_HASH':'test','GUARDIAN_BOT_TOKEN':'test'}),patch('guardian.asyncio.sleep',new=AsyncMock()):
            asyncio.run(self.g.mt_unban_batch(self.cid,job,5))
        edits=[x.args[0] for x in client.call_args_list if isinstance(x.args[0],functions.channels.EditBannedRequest)]
        self.assertEqual(len(edits),1)
        self.assertEqual(edits[0].participant.user_id,801)
        self.assertFalse(edits[0].banned_rights.view_messages)
        self.assertEqual((job['ok'],job['skip'],job['failed']),(1,1,0))
    def test_native_floodwait_preserves_index(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock,patch
        from telethon import types,errors
        client=AsyncMock()
        client.get_me.return_value=SimpleNamespace(bot=True,id=self.g.bot_id)
        client.side_effect=errors.FloodWaitError(request=None,capture=10)
        job={'uid':1,'records':((801,0,'live'),),'index':0,'ok':0,'skip':0,'failed':0,'peers':{801:types.InputPeerUser(801,0)},'channel_peer':types.InputPeerChannel(1234567,0),'retry_at':0}
        with patch('telethon.TelegramClient',return_value=client),patch.dict('os.environ',{'API_ID':'123','API_HASH':'test','GUARDIAN_BOT_TOKEN':'test'}):
            asyncio.run(self.g.mt_unban_batch(self.cid,job,5))
        self.assertEqual(job['index'],0)
        self.assertGreater(job['retry_at'],0)
