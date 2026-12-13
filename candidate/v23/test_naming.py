import unittest
from pathlib import Path
from naming import preview_name, custom_namer
class NamingTests(unittest.TestCase):
    def test_chain(self):
        self.assertEqual(preview_name('IMG_10.JPG',[{'kind':'replace','old':'IMG','value':'Trip'},{'kind':'prefix','value':'A_'},{'kind':'number'}],7),'A_Trip_10_007.JPG')
    def test_regex(self):
        self.assertEqual(preview_name('IMG_10.jpg',[{'kind':'regex','pattern':r'\d+','value':'X'}]),'IMG_X.jpg')
    def test_invalid(self):
        for name in ['../','CON','a:b','a?b']:
            with self.assertRaises(Exception): preview_name('x.jpg',[{'kind':'regex','pattern':'^.*$','value':name}])
    def test_dated(self):
        self.assertEqual(custom_namer(prefix='Trip_')(Path('x.jpg'),0,'2026:12:02 19:00:00').replace('\\','/'),'2026/2026-12-02/Trip_2026-12-02_001.JPG')

    def test_custom_template(self):
        self.assertEqual(custom_namer(folder_template='Family/{YYYY}/{MM}')(Path('x.jpg'),0,'2026:12:02').replace('\\','/'),'Family/2026/12/2026-12-02_001.JPG')
    def test_date_override(self):
        self.assertEqual(custom_namer(date_override='2020:02:29')(Path('x.jpg'),0,None).replace('\\','/'),'2020/2020-02-29/2020-02-29_001.JPG')
    def test_template_traversal(self):
        with self.assertRaises(Exception):custom_namer(folder_template='../{YYYY}')(Path('x.jpg'),0,'2026:12:02')
    def test_insert_delete(self):
        self.assertEqual(preview_name('abc.jpg',[{'kind':'insert','position':1,'value':'X'},{'kind':'delete','position':2,'count':1}]),'aXc.jpg')
