import unittest
from range_rules import parse_range, Approval
class Ranges(unittest.TestCase):
    def test_default(self): self.assertEqual(parse_range(''),(1,100))
    def test_count(self): self.assertEqual(parse_range('500'),(1,500))
    def test_bounds(self): self.assertEqual(parse_range('501-1000'),(501,1000))
    def test_arabic_digits(self): self.assertEqual(parse_range('١٠١-٢٠٠'),(101,200))
    def test_limit(self): self.assertEqual(parse_range('9001-10000'),(9001,10000))
    def test_bad(self):
        for s in ('0','-1','500-100','1-1001','10000-10001','all','a','1.2','1-2-3'):
            with self.subTest(s=s), self.assertRaises(ValueError): parse_range(s)
    def test_scope(self):
        p=Approval(1,-1001,'abc',100,[],(1,100))
        self.assertTrue(p.valid(1,-1001,'abc',now=99))
        self.assertFalse(p.valid(2,-1001,'abc',now=99))
        self.assertFalse(p.valid(1,-1002,'abc',now=99))
        self.assertFalse(p.valid(1,-1001,'wrong',now=99))
        self.assertFalse(p.valid(1,-1001,'abc',now=100))
if __name__=='__main__': unittest.main()
