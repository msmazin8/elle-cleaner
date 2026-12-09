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
