import os,tempfile,unittest
from pathlib import Path
from catalog_db import CatalogDatabase
from common_folders import add_folder,list_folders
from folder_catalog_archive import prepare_archive,archive_record,restore_archive
from folder_recycle import plan_folder_recycle
from indexed_folder_recycle import recycle_indexed_folder,list_archives,reconcile_archive

class IndexedRecycleTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.src=self.root/'source';self.src.mkdir()
        self.photo=self.src/'p.jpg';self.photo.write_bytes(b'original')
        self.db=CatalogDatabase(self.root/'catalog.sqlite');self.addCleanup(self.db.close)
        self.pid=self.db.register_photo(self.photo,rating=4,favorite=True,tags=['trip'])
        add_folder(self.db,self.src)
        self.plan=plan_folder_recycle(self.src)
    def test_failure_restores_index(self):
        def fail(p):raise OSError('native failure')
        with self.assertRaises(OSError):recycle_indexed_folder(self.plan,self.db,trash=fail)
        self.assertEqual(self.db.get_photo(self.photo)['photo_id'],self.pid)
        self.assertEqual(list_folders(self.db),[str(self.src)])
        self.assertFalse(list_archives(self.db))
    def test_recycle_and_restore_same_identity(self):
        staged=self.root/'simulated-trash'
        _,token=recycle_indexed_folder(self.plan,self.db,trash=lambda p:Path(p).rename(staged))
        self.assertEqual(archive_record(self.db,token)['state'],'RECYCLED')
        self.assertIsNone(self.db.get_photo(self.photo))
        staged.rename(self.src)
        restore_archive(self.db,token)
        self.assertEqual(self.db.get_photo(self.photo)['photo_id'],self.pid)
        self.assertIn('trip',self.db.get_photo(self.photo)['tags'])
    def test_missing_after_interruption_is_unconfirmed(self):
        token=prepare_archive(self.plan,self.db)
        self.src.rename(self.root/'elsewhere')
        self.assertEqual(reconcile_archive(self.db,token),'MISSING_UNCONFIRMED')
        self.assertIsNone(self.db.get_photo(self.photo))
        self.assertEqual(archive_record(self.db,token)['state'],'MISSING_UNCONFIRMED')
    def test_restart_before_recycle_restores_original(self):
        token=prepare_archive(self.plan,self.db)
        with CatalogDatabase(self.db.db_path) as reopened:
            self.assertEqual(reconcile_archive(reopened,token),'RESTORED')
            self.assertEqual(reopened.get_photo(self.photo)['photo_id'],self.pid)
    def test_replaced_source_retains_pending_archive(self):
        token=prepare_archive(self.plan,self.db)
        self.src.rename(self.root/'original');self.src.mkdir()
        with self.assertRaises(ValueError):reconcile_archive(self.db,token)
        self.assertEqual(archive_record(self.db,token)['state'],'PREPARED')
    @unittest.skipUnless(os.name=='nt','Windows native recycle')
    def test_actual_native_indexed_folder_recycle(self):
        _,token=recycle_indexed_folder(self.plan,self.db)
        self.assertFalse(self.src.exists())
        self.assertIsNone(self.db.get_photo(self.photo))
        self.assertEqual(archive_record(self.db,token)['state'],'RECYCLED')
