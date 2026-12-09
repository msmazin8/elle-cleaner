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
