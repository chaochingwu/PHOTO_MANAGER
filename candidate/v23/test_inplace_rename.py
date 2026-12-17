import unittest,tempfile,os
from pathlib import Path
from catalog_db import CatalogDatabase
from inplace_rename import plan_names,execute
from organize_catalog import reconcile_organize_catalog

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
class JournaledRenameRecovery(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory()
        self.p=Path(self.t.name)
        self.db=CatalogDatabase(self.p/'db.sqlite')
        self.a=self.p/'a.jpg'
        self.a.write_bytes(b'original')
        self.db.batch_update([self.a],favorite=True,rating=4,add_tags=['tag'])

    def tearDown(self):
        self.db.close()
        self.t.cleanup()

    def test_crash_after_rename_before_catalog_update_is_reconciled(self):
        target=self.p/'b.jpg'
        def move_then_raise(src,dst):
            move(src,dst)
            raise OSError('simulated interruption after rename')
        with self.assertRaisesRegex(OSError,'simulated interruption'):
            execute(plan_names([self.a],['b']),self.db,move_then_raise)
        self.assertFalse(self.a.exists())
        self.assertEqual(target.read_bytes(),b'original')
        report=reconcile_organize_catalog(self.db,self.p/'catalog_path_history')
        self.assertEqual(report['migrated'],1)
        self.assertIsNone(self.db.get_photo(self.a))
        self.assertTrue(self.db.get_photo(target)['favorite'])

    def test_failed_rollback_is_reconciled_forward(self):
        c=self.p/'c.jpg';c.write_bytes(b'second')
        pairs=plan_names([self.a,c],['b','d'])
        target=self.p/'b.jpg'
        def fail_move_and_rollback(src,dst):
            if src==c:raise OSError('second move failed')
            if src==target and dst==self.a:raise OSError('rollback blocked')
            move(src,dst)
        with self.assertRaisesRegex(RuntimeError,'部分復原失敗'):
            execute(pairs,self.db,fail_move_and_rollback)
        self.assertFalse(self.a.exists())
        self.assertEqual(target.read_bytes(),b'original')
        report=reconcile_organize_catalog(self.db,self.p/'catalog_path_history')
        self.assertEqual(report['migrated'],1)
        self.assertTrue(self.db.get_photo(target)['favorite'])
        self.assertIsNone(self.db.get_photo(self.a))

    def test_stale_destination_index_is_archived_without_losing_source_tags(self):
        target=self.p/'b.jpg'
        self.db.register_photo(target,sha256='0'*64)
        self.db.add_tags(target,['stale'])
        execute(plan_names([self.a],['b']),self.db,move)
        current=self.db.get_photo(target)
        self.assertEqual(current['tags'],['tag'])
        archived=self.db.conn.execute(
            "SELECT tags_json FROM catalog_path_conflicts WHERE file_path=?",
            (str(target.resolve()),),
        ).fetchone()
        self.assertIsNotNone(archived)
        self.assertIn('stale',archived['tags_json'])
    def test_terminal_journal_failure_does_not_rollback_committed_rename(self):
        from unittest.mock import patch
        import inplace_rename as module
        target=self.p/'b.jpg'
        original=module._append_journal
        def fail_end(path,record):
            if record.get('event')=='END':raise OSError('end marker disk error')
            return original(path,record)
        with patch.object(module,'_append_journal',side_effect=fail_end):
            done=execute(plan_names([self.a],['b']),self.db,move)
        self.assertEqual(done,[(self.a,target)])
        self.assertTrue(target.exists())
        self.assertIsNotNone(self.db.get_photo(target))
        self.assertIsNone(self.db.get_photo(self.a))
