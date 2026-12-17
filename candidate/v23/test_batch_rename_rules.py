import unittest
from pathlib import Path
from batch_rename_rules import render_stem,stems_for,unchanged_gallery_order
from inplace_rename import plan_names
from tempfile import TemporaryDirectory

class Rules(unittest.TestCase):
    def test_original_and_number(self):
        self.assertEqual(render_stem(Path('中文照片.JPG'),'PRE_*_%N_END',7,4),'PRE_中文照片_0007_END')
    def test_date(self):
        self.assertEqual(render_stem('a.jpg','%D_%N',1,3,'2024-02-29'),'2024-02-29_001')
        for value in ('','2023-02-29','Unknown_Date'):
            with self.assertRaises(ValueError):render_stem('a.jpg','%D',1,3,value)
    def test_preview_placeholder_only_replaces_date_token(self):
        self.assertEqual(render_stem("2000-01-01.jpg","*_%D",1,3,preview_capture=True),"2000-01-01_[待讀拍攝日期]")
    def test_no_recursive_substitution(self):
        self.assertEqual(render_stem('original%N.jpg','*_%N',1,3),'original%N_001')
    def test_no_read_without_date(self):
        def fail(p):raise AssertionError('unexpected read')
        self.assertEqual(stems_for(['a.jpg','b.png'],'new_%N',3,3,date_reader=fail),['new_003','new_004'])
    def test_capture_date(self):
        self.assertEqual(stems_for(['a.jpg','b.png'],'%D_%N',1,2,date_reader=lambda p:'2024-01-01' if p=='a.jpg' else '2024-01-02'),['2024-01-01_01','2024-01-02_02'])
    def test_collision_and_extension(self):
        with TemporaryDirectory() as d:
            p=Path(d)/'a.JPG';p.touch();q=Path(d)/'target.JPG';q.touch()
            with self.assertRaises(FileExistsError):plan_names([p],stems_for([p],'target',1,3))
            self.assertEqual(plan_names([p],stems_for([p],'new_%N',1,3))[0][1].suffix,'.JPG')
    def test_same_order(self):
        self.assertTrue(unchanged_gallery_order([Path('c.jpg'),Path('d.jpg')],{},None,'name',['a.jpg','b.jpg'],{'a.jpg':'c.jpg','b.jpg':'d.jpg'}))
    def test_changed_order(self):
        self.assertFalse(unchanged_gallery_order([Path('z.jpg'),Path('b.jpg')],{},None,'name',['a.jpg','b.jpg'],{'a.jpg':'z.jpg'}))
    def test_filter_and_modified(self):
        self.assertTrue(unchanged_gallery_order([Path('c.jpg'),Path('b.png')],{}, {'.jpg'},'name',['a.jpg'],{'a.jpg':'c.jpg'}))
        self.assertTrue(unchanged_gallery_order([Path('z.jpg'),Path('b.jpg')],{'z.jpg':(1,3),'b.jpg':(1,2)},None,'modified',['a.jpg','b.jpg'],{'a.jpg':'z.jpg'}))
    def test_incomplete_rows(self):
        self.assertFalse(unchanged_gallery_order([Path('a.jpg')],{},None,'name',[],{}))
