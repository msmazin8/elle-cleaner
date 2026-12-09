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
