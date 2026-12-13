import json,tempfile,unittest
from pathlib import Path
from threading import Event
from catalog_db import CatalogDatabase
from common_folders import add_folder,list_folders
from folder_recycle import plan_folder_recycle
from folder_catalog_archive import prepare_archive,archive_record,restore_archive

class FolderArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.src=self.root/'source';self.src.mkdir()
        self.photo=self.src/'p.jpg';self.photo.write_bytes(b'original')
        self.other=self.root/'other.jpg';self.other.write_bytes(b'unrelated')
        self.db=CatalogDatabase(self.root/'catalog.sqlite');self.addCleanup(self.db.close)
        self.pid=self.db.register_photo(self.photo,sha256='old-catalog-hash',favorite=True,rating=4,tags=['trip'])
        self.db.register_photo(self.other,rating=2)
        add_folder(self.db,self.src)
        self.plan=plan_folder_recycle(self.src)
    def test_persist_archive_and_exact_restore(self):
        token=prepare_archive(self.plan,self.db)
        self.assertTrue(self.photo.exists())
        self.assertIsNone(self.db.get_photo(self.photo))
        self.assertEqual(self.db.get_photo(self.other)['rating'],2)
        self.assertFalse(list_folders(self.db))
        with CatalogDatabase(self.db.db_path) as reopened:
            row=archive_record(reopened,token)
            self.assertEqual(row['state'],'PREPARED')
            self.assertEqual(json.loads(row['payload'])['photos'][0]['photo_id'],self.pid)
            self.assertEqual(restore_archive(reopened,token),self.src)
            rec=reopened.get_photo(self.photo)
            self.assertEqual(rec['photo_id'],self.pid)
            self.assertEqual(rec['rating'],4);self.assertTrue(rec['favorite'])
            self.assertIn('trip',rec['tags']);self.assertEqual(rec['sha256'],'old-catalog-hash')
            self.assertEqual(list_folders(reopened),[str(self.src)])
            self.assertEqual(archive_record(reopened,token)['state'],'RESTORED')
    def test_same_path_replacement_never_inherits_metadata(self):
        token=prepare_archive(self.plan,self.db)
        self.photo.rename(self.src/'old.jpg')
        self.photo.write_bytes(b'original')
        with self.assertRaises(ValueError):restore_archive(self.db,token)
        self.assertIsNone(self.db.get_photo(self.photo))
        self.assertEqual(archive_record(self.db,token)['state'],'PREPARED')
    def test_changed_bytes_rejected(self):
        token=prepare_archive(self.plan,self.db)
        self.photo.write_bytes(b'changed')
        with self.assertRaises(ValueError):restore_archive(self.db,token)
        self.assertEqual(archive_record(self.db,token)['state'],'PREPARED')
    def test_conflict_preserves_new_index_and_archive(self):
        token=prepare_archive(self.plan,self.db)
        self.db.register_photo(self.photo,rating=1,tags=['new'])
        with self.assertRaises(ValueError):restore_archive(self.db,token)
        self.assertEqual(self.db.get_photo(self.photo)['rating'],1)
        self.assertEqual(archive_record(self.db,token)['state'],'PREPARED')
    def test_cancel_preserves_original(self):
        stop=Event();stop.set()
        with self.assertRaises(ValueError):prepare_archive(self.plan,self.db,cancel=stop)
        self.assertEqual(self.db.get_photo(self.photo)['photo_id'],self.pid)
        self.assertEqual(self.photo.read_bytes(),b'original')
    def test_transaction_failure_preserves_active_index(self):
        self.db.conn.execute("CREATE TRIGGER reject_detach BEFORE DELETE ON photos BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(Exception):prepare_archive(self.plan,self.db)
        self.assertEqual(self.db.get_photo(self.photo)['photo_id'],self.pid)
        self.assertEqual(list_folders(self.db),[str(self.src)])
    def test_unfinished_archive_blocks_duplicate(self):
        token=prepare_archive(self.plan,self.db)
        with self.assertRaises(ValueError):prepare_archive(self.plan,self.db)
        self.assertEqual(archive_record(self.db,token)['state'],'PREPARED')
