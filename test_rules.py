import unittest
from types import SimpleNamespace
from rules import flags, eligible

def user(**kwargs):
    return SimpleNamespace(**({'id': 42, 'deleted': False, 'fake': False, 'scam': False, 'min': False} | kwargs))

class Safety(unittest.TestCase):
    def test_each_flag(self):
        for label in ('deleted','fake','scam'):
            with self.subTest(label=label):
                self.assertTrue(eligible(user(**{label:True}), 'ChannelParticipant', set()))
    def test_normal(self):
        self.assertFalse(eligible(user(), 'ChannelParticipant', set()))
    def test_admin_creator_unknown(self):
        for role in ('ChannelParticipantAdmin','ChannelParticipantCreator','NoneType','ChannelParticipantBanned','ChannelParticipantSelf'):
            self.assertFalse(eligible(user(deleted=True),role,set()))
    def test_protected(self):
        self.assertFalse(eligible(user(fake=True),'ChannelParticipant',{42}))
    def test_min(self):
        self.assertFalse(eligible(user(scam=True,min=True),'ChannelParticipant',set()))
    def test_missing_user(self):
        self.assertFalse(eligible(None,'ChannelParticipant',set()))
    def test_overlapping_flags(self):
        self.assertEqual(flags(user(fake=True,scam=True)),('Fake','Scam'))
    def test_no_heuristic(self):
        self.assertFalse(eligible(user(bot=True,username=None,photo=None),'ChannelParticipant',set()))
if __name__ == '__main__': unittest.main()
