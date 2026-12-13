import unittest,tempfile,os
from pathlib import Path
from catalog_db import CatalogDatabase
from inplace_rename import plan_names,execute

from qa_helpers import move_without_overwrite as move
class Tests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.p=Path(self.t.name);self.db=CatalogDatabase(self.p/'db.sqlite');self.a=self.p/'a.jpg';self.a.write_bytes(b'original');self.db.batch_update([self.a],favorite=True,rating=4,add_tags=['tag'])
    def tearDown(self):self.db.close();self.t.cleanup()
    def test_rename_undo(self):
        pairs=plan_names([self.a],['b']);execute(pairs,self.db,move);b=self.p/'b.jpg';self.assertFalse(self.a.exists());self.assertEqual(b.read_bytes(),b'original');r=self.db.get_photo(b);self.assertTrue(r['favorite']);self.assertEqual(r['rating'],4);self.assertEqual(r['tags'],['tag']);execute(plan_names([b],['a']),self.db,move);self.assertTrue(self.a.exists())
    def test_collision(self):
        (self.p/'B.jpg').touch();self.assertRaises(FileExistsError,plan_names,[self.a],['b'])
    def test_invalid(self):
        for n in ['CON','../x','a?','x.','']:self.assertRaises(ValueError,plan_names,[self.a],[n])
    def test_rollback(self):
        c=self.p/'c.jpg';c.touch();pairs=plan_names([self.a,c],['b','d'])
        def fail(a,b):
            if a==c:raise OSError('test')
            move(a,b)
        self.assertRaises(OSError,execute,pairs,self.db,fail);self.assertTrue(self.a.exists());self.assertTrue(self.db.get_photo(self.a)['favorite'])
if __name__=='__main__':unittest.main()

class BatchAtScale(unittest.TestCase):
    def test_300_names_with_one_directory_enumeration(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            src=[root/f'old_{i:03d}.jpg' for i in range(300)]
            for p in src:p.write_bytes(p.name.encode())
            for i in range(2700):(root/f'other_{i:04d}.jpg').touch()
            real_iterdir=os.scandir
            scanned=[]
            def count(p):
                scanned.append(p)
                return real_iterdir(p)
            with patch.object(os,'scandir',count):
                pairs=plan_names(src,[f'new_{i:03d}' for i in range(300)])
            self.assertEqual(scanned,[root])
            with CatalogDatabase(root/'test_catalog.sqlite') as db:
                db.batch_update([src[0]],favorite=True,rating=4,add_tags=['keep'])
                if os.name=='nt':done=execute(pairs,db)
                else:done=execute(pairs,db,move)
                self.assertEqual(done,pairs)
                self.assertEqual(len(list(root.glob('*.jpg'))),3000)
                self.assertTrue(all(not a.exists() and b.read_bytes()==a.name.encode() for a,b in pairs))
                self.assertEqual(db.get_photo(pairs[0][1])['tags'],['keep'])
                self.assertEqual(db.get_photo(pairs[0][1])['rating'],4)
                self.assertTrue(db.get_photo(pairs[0][1])['favorite'])

    def test_conflicts_leave_both_files_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/'source.jpg'; old=Path(d)/'TARGET.JPG'
            src.write_bytes(b'source'); old.write_bytes(b'distinct')
            with self.assertRaises(FileExistsError):plan_names([src],['target'])
            self.assertEqual((src.read_bytes(),old.read_bytes()),(b'source',b'distinct'))

    def test_late_destination_conflict_rolls_back(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            a=root/'a.jpg'; b=root/'b.jpg'
            a.write_bytes(b'a'); b.write_bytes(b'b')
            pairs=plan_names([a,b],['c','d']); c,late=(pair[1] for pair in pairs)
            late.write_bytes(b'external')
            with CatalogDatabase(root/'test_catalog.sqlite') as db:
                db.batch_update([a],favorite=True)
                if os.name=='nt':args=()
                else:args=(move,)
                with self.assertRaises(FileExistsError):execute(pairs,db,*args)
                self.assertEqual((a.read_bytes(),b.read_bytes(),late.read_bytes()),(b'a',b'b',b'external'))
                self.assertFalse(c.exists())
                self.assertTrue(db.get_photo(a)['favorite'])
