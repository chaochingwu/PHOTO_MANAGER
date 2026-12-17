import tempfile, unittest
from pathlib import Path
from catalog_db import CatalogDatabase
from safe_move import move_files
from organize_catalog import reconcile_organize_catalog

from qa_helpers import move_without_overwrite as rename
class TestMove(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.root=Path(self.t.name);self.dest=self.root/'dest';self.dest.mkdir();self.a=self.root/'a.jpg';self.a.write_bytes(b'photo');self.db=CatalogDatabase(self.root/'db.sqlite');self.db.batch_update([self.a],favorite=True,rating=4,add_tags=['tag'])
    def tearDown(self):self.db.close();self.t.cleanup()
    def test_move(self):
        move_files([self.a],self.dest,self.db,rename);b=self.dest/self.a.name;self.assertFalse(self.a.exists());self.assertEqual(b.read_bytes(),b'photo');self.assertEqual(self.db.get_photo(b)['tags'],['tag']);self.assertTrue(self.db.get_photo(b)['favorite'])
    def test_collision(self):
        (self.dest/'A.JPG').touch();self.assertRaises(FileExistsError,move_files,[self.a],self.dest,self.db,rename);self.assertTrue(self.a.exists())
    def test_rollback(self):
        c=self.root/'c.jpg';c.touch()
        def fail(a,b):
            if a.resolve()==c.resolve():raise OSError('test')
            rename(a,b)
        self.assertRaises(OSError,move_files,[self.a,c],self.dest,self.db,fail);self.assertTrue(self.a.exists());self.assertEqual(self.a.read_bytes(),b'photo');self.assertTrue(c.exists());self.assertFalse((self.dest/self.a.name).exists());self.assertFalse((self.dest/c.name).exists());self.assertTrue(self.db.get_photo(self.a)['favorite'])
    def test_same(self):self.assertRaises(ValueError,move_files,[self.a],self.root,self.db,rename)
    def test_crash_after_move_before_catalog_update_is_reconciled(self):
        target=self.dest/self.a.name
        def move_then_raise(src,dst):
            rename(src,dst)
            raise OSError('simulated interruption after move')
        with self.assertRaisesRegex(OSError,'simulated interruption'):
            move_files([self.a],self.dest,self.db,move_then_raise)
        self.assertFalse(self.a.exists())
        self.assertEqual(target.read_bytes(),b'photo')
        report=reconcile_organize_catalog(self.db,self.root/'catalog_path_history')
        self.assertEqual(report['migrated'],1)
        self.assertTrue(self.db.get_photo(target)['favorite'])
        self.assertIsNone(self.db.get_photo(self.a))
    def test_terminal_journal_failure_does_not_rollback_committed_move(self):
        from unittest.mock import patch
        import safe_move as module
        target=self.dest/self.a.name
        original=module._append
        def fail_end(path,record):
            if record.get('event')=='END':raise OSError('end marker disk error')
            return original(path,record)
        with patch.object(module,'_append',side_effect=fail_end):
            done=move_files([self.a],self.dest,self.db,rename)
        self.assertEqual([(a.resolve(),b.resolve()) for a,b in done],[(self.a.resolve(),target.resolve())])
        self.assertTrue(target.exists())
        self.assertIsNotNone(self.db.get_photo(target))
        self.assertIsNone(self.db.get_photo(self.a))
