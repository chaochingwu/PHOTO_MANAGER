import os,tempfile,unittest
from pathlib import Path
from threading import Event
from catalog_db import CatalogDatabase
from common_folders import add_folder
from folder_recycle import plan_folder_recycle,execute_folder_recycle

class FolderRecycleTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.src=self.root/'source';self.src.mkdir()
        (self.src/'empty').mkdir()
        self.photo=self.src/'p.jpg';self.photo.write_bytes(b'original')
        self.db=CatalogDatabase(self.root/'catalog.sqlite');self.addCleanup(self.db.close)
        self.plan=plan_folder_recycle(self.src)
    def test_indexed_folder_blocked(self):
        self.db.register_photo(self.photo,rating=4,tags=['keep'])
        calls=[]
        with self.assertRaises(ValueError):execute_folder_recycle(self.plan,self.db,trash=calls.append)
        self.assertFalse(calls);self.assertEqual(self.photo.read_bytes(),b'original')
        self.assertEqual(self.db.get_photo(self.photo)['rating'],4)
    def test_common_folder_blocked(self):
        add_folder(self.db,self.src/'empty')
        calls=[]
        with self.assertRaises(ValueError):execute_folder_recycle(self.plan,self.db,trash=calls.append)
        self.assertFalse(calls);self.assertTrue(self.photo.exists())
    def test_cancel_and_replaced_source(self):
        cancel=Event();cancel.set();calls=[]
        with self.assertRaises(ValueError):execute_folder_recycle(self.plan,self.db,cancel=cancel,trash=calls.append)
        self.src.rename(self.root/'old');self.src.mkdir()
        with self.assertRaises(ValueError):execute_folder_recycle(self.plan,self.db,trash=calls.append)
        self.assertFalse(calls)
    def test_native_error_retains_source_no_fallback(self):
        def fail(p):raise OSError('native recycle unavailable')
        with self.assertRaises(OSError):execute_folder_recycle(self.plan,self.db,trash=fail)
        self.assertEqual(self.photo.read_bytes(),b'original')
    def test_protected_ancestor_and_recovery_tree(self):
        with self.assertRaises(ValueError):plan_folder_recycle(self.src,protected=(self.src/'empty',))
        (self.src/'.PHOTO_MANAGER_RECOVERY').mkdir()
        calls=[]
        with self.assertRaises(ValueError):execute_folder_recycle(self.plan,self.db,trash=calls.append)
        self.assertFalse(calls)
    @unittest.skipUnless(os.name=='nt','Windows native recycle only')
    def test_actual_native_folder_recycle(self):
        result=execute_folder_recycle(self.plan,self.db)
        self.assertEqual(result,self.src)
        self.assertFalse(self.src.exists())
