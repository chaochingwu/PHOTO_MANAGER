import tempfile,unittest
from pathlib import Path
from catalog_db import CatalogDatabase
from folder_catalog_archive import prepare_archive,archive_record
from folder_recycle import plan_folder_recycle
from indexed_folder_recycle import recycle_indexed_folder,reconcile_archive

class PendingArchiveTests(unittest.TestCase):
    def test_unresolved_archive_blocks_another_recycle(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()
            a=root/'a';b=root/'b';a.mkdir();b.mkdir()
            photo=a/'a.jpg';photo.write_bytes(b'a')
            other=b/'b.jpg';other.write_bytes(b'b')
            with CatalogDatabase(root/'catalog.sqlite') as db:
                db.register_photo(photo,rating=4)
                token=prepare_archive(plan_folder_recycle(a),db)
                calls=[]
                with self.assertRaises(ValueError):
                    recycle_indexed_folder(plan_folder_recycle(b),db,trash=calls.append)
                self.assertEqual(calls,[]);self.assertTrue(other.exists())
                self.assertEqual(archive_record(db,token)['state'],'PREPARED')
                self.assertEqual(reconcile_archive(db,token),'RESTORED')
                self.assertEqual(db.get_photo(photo)['rating'],4)
