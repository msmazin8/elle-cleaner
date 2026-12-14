import os
import tempfile
import unittest
from unittest.mock import AsyncMock
os.environ.setdefault('DATA_DIR',tempfile.mkdtemp())
from main import Cleaner, Store
from telethon import types, errors

class OnboardingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot=Cleaner.__new__(Cleaner)
        self.bot.owner=1
        self.bot.required_channel='@elle_msz8'
        self.bot.required_peer='channel'
        self.bot.membership_ready=True
        self.bot.pending={2:'approval'}
        self.bot.subscription_prompt=AsyncMock()
        self.bot.client=AsyncMock()
        self.bot.client.get_input_entity=AsyncMock(return_value='user')
    async def test_owner_recovery(self):
        self.assertTrue(await self.bot.membership(1))
        self.bot.client.assert_not_called()
    async def test_not_member(self):
        self.bot.client.side_effect=errors.UserNotParticipantError(request=None)
        self.assertFalse(await self.bot.gate(2))
        self.assertNotIn(2,self.bot.pending)
        self.bot.subscription_prompt.assert_awaited_once_with(2,False)
    async def test_outage_fails_closed(self):
        self.bot.client.side_effect=RuntimeError()
        self.assertFalse(await self.bot.gate(2))
        self.bot.subscription_prompt.assert_awaited_once_with(2,None)
    async def test_member(self):
        from datetime import datetime, timezone
        from types import SimpleNamespace
        self.bot.client.return_value=SimpleNamespace(participant=types.ChannelParticipant(user_id=2,date=datetime.now(timezone.utc)))
        self.assertTrue(await self.bot.gate(2))
        self.bot.subscription_prompt.assert_not_awaited()
    def test_persistence(self):
        with tempfile.TemporaryDirectory() as d:
            s=Store(os.path.join(d,'test.db'))
            self.assertFalse(s.onboarded(2))
            s.mark_onboarded(2)
            s.set_setting('guide_ids','5,6')
            s.db.close()
            s=Store(os.path.join(d,'test.db'))
            self.assertTrue(s.onboarded(2))
            self.assertEqual(s.setting('guide_ids'),'5,6')
            s.db.close()


class ChatLinkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from unittest.mock import Mock
        self.bot=Cleaner.__new__(Cleaner)
        self.bot.client=AsyncMock()
        self.bot.store=Mock()
        self.bot.store.language.return_value='en'
        self.bot.store.list.return_value=[]
        self.bot.required_peer=None
        self.bot.pending={}
        self.bot.authorize=AsyncMock()
        self.bot.send=AsyncMock()
    def chat(self,group):
        from datetime import datetime,timezone
        return types.Channel(id=1234567,title='Example',photo=types.ChatPhotoEmpty(),date=datetime.now(timezone.utc),access_hash=123,broadcast=not group,megagroup=group)
    async def test_link_supergroup(self):
        self.bot.client.get_entity.return_value=self.chat(True)
        await self.bot.add(2,'@example','group')
        self.bot.authorize.assert_awaited_once()
        self.bot.store.add.assert_called_once()
    async def test_link_channel(self):
        self.bot.client.get_entity.return_value=self.chat(False)
        await self.bot.add(2,'@example','channel')
        self.bot.store.add.assert_called_once()
    async def test_wrong_kind_rejected(self):
        self.bot.client.get_entity.return_value=self.chat(False)
        with self.assertRaises(ValueError):
            await self.bot.add(2,'@example','group')
        self.bot.store.add.assert_not_called()
    async def test_admin_check_required(self):
        self.bot.client.get_entity.return_value=self.chat(True)
        self.bot.authorize.side_effect=PermissionError()
        with self.assertRaises(PermissionError):
            await self.bot.add(2,'@example','group')
        self.bot.store.add.assert_not_called()


class BulkScanTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from unittest.mock import Mock
        from types import SimpleNamespace
        self.bot=Cleaner.__new__(Cleaner)
        b=self.bot
        b.client=AsyncMock()
        b.store=Mock()
        b.store.language.return_value='en'
        b.store.active.return_value=(-1001234567,'chat')
        b.owner=1
        b.bot_id=99
        b.trusted={88}
        b.pending={}
        b.last_scan={}
        b.cooldown=0
        b.batch=25
        b.allow_bans=True
        b.active_job=None
        b.cancel_job=False
        b.authorize=AsyncMock()
        b.gate=AsyncMock(return_value=True)
        b.send=AsyncMock()
        b.client.return_value=SimpleNamespace(full_chat=SimpleNamespace(participants_count=42))
    def user(self,uid,deleted=True,fake=False,admin=False):
        from datetime import datetime,timezone
        u=types.User(id=uid,access_hash=123,deleted=deleted,fake=fake)
        u.participant=types.ChannelParticipant(user_id=uid,date=datetime.now(timezone.utc))
        if admin:
            u.participant=type('ChannelParticipantAdmin',(),{})()
        return u
    async def test_full_scan_no_batch_cap(self):
        from unittest.mock import Mock
        users=[self.user(i) for i in range(100,140)]+[self.user(200,False,True),self.user(88)]
        async def iterator():
            for u in users: yield u
        self.bot.client.iter_participants=Mock(return_value=iterator())
        await self.bot.scan(2,None)
        self.bot.client.iter_participants.assert_called_once_with('chat',limit=None)
        p=self.bot.pending[2]
        self.assertEqual(len(p.candidates),40)
        self.assertTrue(p.deleted_only)
        self.assertTrue(all('Deleted' in c[2] for c in p.candidates))
        self.assertNotIn(88,[c[0] for c in p.candidates])
    async def test_bulk_cleanup_revalidates_deleted_and_protects(self):
        from range_rules import Approval
        from types import SimpleNamespace
        from unittest.mock import patch
        from time import monotonic
        b=self.bot
        b.pending[2]=Approval(2,-1001234567,'abc',monotonic()+60,[(100,types.InputPeerUser(100,123),('Deleted',)),(101,types.InputPeerUser(101,123),('Deleted',)),(88,types.InputPeerUser(88,123),('Deleted',))],(1,3))
        b.pending[2].deleted_only=True
        async def api(req):
            from telethon import functions
            if isinstance(req,functions.channels.GetParticipantRequest):
                target=req.participant.user_id
                u=self.user(target,deleted=(target==100),fake=True)
                return SimpleNamespace(users=[u],participant=u.participant)
            return True
        b.client.side_effect=api
        with patch('main.asyncio.sleep',new=AsyncMock()):
            await b.cleanup(2,'abc')
        from telethon import functions
        bans=[x.args[0] for x in b.client.call_args_list if isinstance(x.args[0],functions.channels.EditBannedRequest)]
        self.assertEqual(len(bans),1)
        self.assertEqual(bans[0].participant.user_id,100)
        self.assertNotIn(2,b.pending)
