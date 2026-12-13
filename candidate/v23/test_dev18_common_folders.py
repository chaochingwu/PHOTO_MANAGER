import os,tempfile,unittest
from pathlib import Path
from catalog_db import CatalogDatabase
from common_folders import add_folder,list_folders,remove_folder,open_folder
from folder_move_dev13 import plan_folder_move,execute_folder_move

class CommonFoldersTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.src=self.root/'source';self.src.mkdir()
        self.sub=self.src/'child';self.sub.mkdir()
        self.dest=self.root/'dest';self.dest.mkdir()
        self.db=CatalogDatabase(self.root/'catalog.sqlite');self.addCleanup(self.db.close)
    def test_persist_and_remove_shortcut_only(self):
        add_folder(self.db,self.sub);add_folder(self.db,self.sub)
        with CatalogDatabase(self.db.db_path) as another:
            self.assertEqual(list_folders(another),[str(self.sub)])
            self.assertEqual(open_folder(another,self.sub),self.sub)
            self.assertTrue(remove_folder(another,self.sub))
            self.assertEqual(list_folders(another),[])
        self.assertTrue(self.sub.is_dir())
    def test_replaced_folder_rejected(self):
        add_folder(self.db,self.sub)
        self.sub.rename(self.src/'old-child');self.sub.mkdir()
        with self.assertRaises(ValueError):open_folder(self.db,self.sub)
        self.assertEqual(list_folders(self.db),[str(self.sub)])
    @unittest.skipUnless(os.name=='nt','Windows native directory move')
    def test_move_remaps_root_and_child(self):
        add_folder(self.db,self.src);add_folder(self.db,self.sub)
        target=execute_folder_move(plan_folder_move(self.src,self.dest),self.db)
        self.assertEqual(set(list_folders(self.db)),{str(target),str(target/'child')})
        self.assertEqual(open_folder(self.db,target/'child'),target/'child')
    @unittest.skipUnless(os.name=='nt','Windows native directory move')
    def test_bookmark_failure_rolls_back_filesystem_and_catalog(self):
        add_folder(self.db,self.sub)
        self.db.conn.execute("CREATE TRIGGER reject_bookmark BEFORE UPDATE OF path ON common_folders BEGIN SELECT RAISE(ABORT,'test'); END")
        plan=plan_folder_move(self.src,self.dest)
        with self.assertRaises(Exception):execute_folder_move(plan,self.db)
        self.assertTrue(self.sub.is_dir());self.assertFalse(plan.target.exists())
        self.assertEqual(list_folders(self.db),[str(self.sub)])
