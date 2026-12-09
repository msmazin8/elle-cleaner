import unittest
from unittest.mock import Mock
from connect import Store, Desk, APIError

def message(uid,mid,text=None,**extra):
    m={'chat':{'type':'private','id':uid},'from':{'id':uid},'message_id':mid,**extra}
    if text is not None: m['text']=text
    return {'message':m}

class DeskTests(unittest.TestCase):
    def setUp(self):
        self.s=Store(':memory:')
        self.a=Mock()
        self.a.send.return_value={'message_id':90}
        self.a.copy.return_value={'message_id':91}
        self.d=Desk(self.a,self.s,1)
    def tearDown(self):
        self.s.db.close()
    def test_requires_category(self):
        self.d.handle(message(2,1,'hello'))
        self.a.copy.assert_not_called()
    def test_private_routing(self):
        self.s.choose(2,'support')
        self.d.handle(message(2,3,'hello'))
        self.a.copy.assert_called_with(1,2,3)
        self.assertEqual(self.s.lookup(91)[1],2)
        self.d.handle(message(1,92,'reply',reply_to_message={'message_id':91}))
        self.a.copy.assert_called_with(2,1,92)
    def test_nonowner_cannot_reply_as_admin(self):
        self.s.choose(2,'support')
        t,_=self.s.ticket(2)
        self.s.route(91,t)
        self.d.handle(message(3,4,'bad',reply_to_message={'message_id':91}))
        self.a.copy.assert_not_called()
    def test_block(self):
        self.s.choose(2,'support')
        self.s.block(2,True)
        self.d.handle(message(2,3,'hello'))
        self.a.copy.assert_not_called()
    def test_close(self):
        self.s.choose(2,'support')
        t,_=self.s.ticket(2)
        self.s.route(91,t)
        self.d.handle(message(1,92,'/close '+str(t)))
        self.assertIsNotNone(self.s.by_id(t)[2])
        self.assertIsNone(self.s.user(2)[0])
        self.d.handle(message(1,93,'reply',reply_to_message={'message_id':91}))
        self.a.copy.assert_not_called()
    def test_cancel(self):
        self.s.choose(2,'support')
        t,_=self.s.ticket(2)
        self.d.handle(message(2,4,'/cancel'))
        self.assertIsNotNone(self.s.by_id(t)[2])
        self.assertIsNone(self.s.user(2)[0])
    def test_group_ignored(self):
        u=message(2,3,'hi')
        u['message']['chat']['type']='group'
        self.d.handle(u)
        self.a.send.assert_not_called()
    def test_media(self):
        self.s.choose(2,'bug')
        self.d.handle(message(2,3,photo=[{'file_id':'id'}]))
        self.a.copy.assert_called_with(1,2,3)
    def test_rate(self):
        self.s.choose(2,'support')
        self.assertTrue(self.s.rate(2,100))
        self.assertFalse(self.s.rate(2,101))
        self.assertTrue(self.s.rate(2,104))
    def test_offset(self):
        self.s.save_offset(123)
        self.assertEqual(self.s.offset(),123)

class StorageTests(unittest.TestCase):
    def test_snapshot_contains_ticket_and_offset(self):
        import tempfile
        import sqlite3
        from pathlib import Path
        from connect import BucketStorage
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'db.sqlite3'
            store=Store(p)
            store.choose(5,'support')
            tid,_=store.ticket(5)
            store.route(55,tid)
            store.save_offset(101)
            storage=BucketStorage.__new__(BucketStorage)
            storage.bucket='private'
            storage.client=Mock()
            def inspect(path,bucket,key):
                with sqlite3.connect(path) as db:
                    self.assertEqual(db.execute('select ticket from routes where mid=55').fetchone()[0],tid)
                    self.assertEqual(db.execute("select value from config where key='offset'").fetchone()[0],'101')
            storage.client.upload_file.side_effect=inspect
            storage.save(store,p)
            storage.client.upload_file.assert_called_once()
            store.db.close()
