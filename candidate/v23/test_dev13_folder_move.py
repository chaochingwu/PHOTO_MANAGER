import os, tempfile, unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch
from catalog_db import CatalogDatabase
from folder_move_dev13 import plan_folder_move, execute_folder_move

@unittest.skipUnless(os.name=='nt','Windows native directory rename')
class FolderMoveTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.src=self.root/'source_%';self.dst=self.root/'destination'
        self.src.mkdir();self.dst.mkdir();(self.src/'sub').mkdir();(self.src/'empty').mkdir()
        self.photo=self.src/'sub'/'photo.jpg';self.photo.write_bytes(b'original')
        self.db=CatalogDatabase(self.root/'catalog.sqlite');self.addCleanup(self.db.close)
        self.pid=self.db.register_photo(self.photo,sha256='test-hash',favorite=True,rating=4,tags=['trip'])
    def test_rename_preserves_catalog_and_structure(self):
        plan=plan_folder_move(self.src,self.root,'renamed')
        with patch('builtins.open',side_effect=AssertionError('No photo content reads')):
            target=execute_folder_move(plan,self.db)
        new=target/'sub'/'photo.jpg'
        self.assertFalse(self.src.exists());self.assertTrue((target/'empty').is_dir())
        self.assertEqual(new.read_bytes(),b'original')
        rec=self.db.get_photo(new)
        self.assertEqual(rec['photo_id'],self.pid);self.assertEqual(rec['rating'],4)
        self.assertTrue(rec['favorite']);self.assertIn('trip',rec['tags'])
        self.assertIsNone(self.db.get_photo(self.photo))
    def test_move_to_another_parent(self):
        plan=plan_folder_move(self.src,self.dst)
        target=execute_folder_move(plan,self.db)
        self.assertEqual(target,self.dst/self.src.name)
        self.assertEqual((target/'sub'/'photo.jpg').read_bytes(),b'original')
    def test_collision_and_recursive(self):
        with self.assertRaises(ValueError):plan_folder_move(self.src,self.src/'sub')
        (self.dst/self.src.name).mkdir()
        with self.assertRaises(FileExistsError):plan_folder_move(self.src,self.dst)
        self.assertTrue(self.photo.exists())
    def test_stale_catalog_destination(self):
        plan=plan_folder_move(self.src,self.dst)
        self.db.register_photo(plan.target/'stale.jpg',rating=5)
        with self.assertRaises(ValueError):execute_folder_move(plan,self.db)
        self.assertTrue(self.photo.exists());self.assertFalse(plan.target.exists())
    def test_cancel_and_replaced_source(self):
        plan=plan_folder_move(self.src,self.dst);stop=Event();stop.set()
        with self.assertRaises(ValueError):execute_folder_move(plan,self.db,cancel=stop)
        self.src.rename(self.root/'old');self.src.mkdir()
        with self.assertRaises(ValueError):execute_folder_move(plan,self.db)
        self.assertFalse(plan.target.exists());self.assertTrue((self.root/'old'/'sub'/'photo.jpg').exists())
    def test_transaction_failure_rolls_back_native_move(self):
        plan=plan_folder_move(self.src,self.dst)
        self.db.conn.execute("CREATE TRIGGER reject_path BEFORE UPDATE OF file_path ON photos BEGIN SELECT RAISE(ABORT, 'test'); END")
        with self.assertRaises(Exception):execute_folder_move(plan,self.db)
        self.assertTrue(self.photo.exists());self.assertFalse(plan.target.exists())
        self.assertEqual(self.db.get_photo(self.photo)['photo_id'],self.pid)
    def test_recovery_subtree_rejected(self):
        plan=plan_folder_move(self.src,self.dst)
        (self.src/'.photo_manager_recovery').mkdir()
        with self.assertRaises(ValueError):execute_folder_move(plan,self.db)
        self.assertTrue(self.photo.exists());self.assertFalse(plan.target.exists())
    def test_intent_before_move_recovery(self):
        from folder_move_dev13 import _record_intent, _read_intent, recover_folder_move
        plan=plan_folder_move(self.src,self.dst)
        _record_intent(plan,self.db)
        self.assertTrue(recover_folder_move(self.db))
        self.assertIsNone(_read_intent(self.db))
        self.assertTrue(self.photo.exists())

    def test_real_process_exit_after_rename(self):
        import subprocess,sys
        from folder_move_dev13 import _read_intent, recover_folder_move
        child="import os,sys; from catalog_db import CatalogDatabase; from folder_move_dev13 import plan_folder_move,execute_folder_move; db=CatalogDatabase(sys.argv[1]); plan=plan_folder_move(sys.argv[2],sys.argv[3]); exec('def crash(src,dst):\\n os.rename(src,dst)\\n os._exit(73)'); execute_folder_move(plan,db,move=crash)"
        plan=plan_folder_move(self.src,self.dst)
        result=subprocess.run([sys.executable,'-c',child,str(self.db.db_path),str(self.src),str(self.dst)],timeout=30)
        self.assertEqual(result.returncode,73)
        self.assertFalse(self.src.exists())
        self.assertTrue((plan.target/'sub'/'photo.jpg').exists())
        self.assertIsNotNone(_read_intent(self.db))
        self.assertEqual(self.db.get_photo(self.photo)['photo_id'],self.pid)
        self.assertTrue(recover_folder_move(self.db))
        self.assertTrue(self.photo.exists())
        self.assertEqual(self.photo.read_bytes(),b'original')
        self.assertFalse(plan.target.exists())
        self.assertIsNone(_read_intent(self.db))
        self.assertEqual(self.db.get_photo(self.photo)['rating'],4)

    def test_ambiguous_paths_retain_intent(self):
        from folder_move_dev13 import _record_intent,_read_intent,recover_folder_move
        plan=plan_folder_move(self.src,self.dst)
        _record_intent(plan,self.db)
        plan.target.mkdir()
        with self.assertRaises(ValueError):recover_folder_move(self.db)
        self.assertTrue(self.photo.exists())
        self.assertTrue(plan.target.is_dir())
        self.assertIsNotNone(_read_intent(self.db))

    def test_success_clears_intent(self):
        from folder_move_dev13 import _read_intent
        plan=plan_folder_move(self.src,self.dst)
        execute_folder_move(plan,self.db)
        self.assertIsNone(_read_intent(self.db))
