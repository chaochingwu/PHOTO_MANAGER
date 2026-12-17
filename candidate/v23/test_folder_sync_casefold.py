"""Windows case-insensitive path collision regression tests."""
import tempfile
import unittest
from pathlib import Path

from folder_sync import FolderSyncManager
from safe_file_engine import SafeFileEngine, RaceConditionError


class FolderSyncCasefoldTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.source=self.root/'source'
        self.dest=self.root/'dest'
        self.source.mkdir();self.dest.mkdir()
        self.engine=SafeFileEngine(self.root/'state')
        self.manager=FolderSyncManager(self.source,self.dest,self.engine,state_file=self.root/'sync.json')

    def test_case_only_path_difference_is_conflict_even_when_bytes_match(self):
        (self.source/'IMG.jpg').write_bytes(b'same')
        (self.dest/'img.JPG').write_bytes(b'same')
        preview=self.manager.preview_supplement()
        self.assertEqual(len(preview),1)
        self.assertEqual(preview[0][1],'CONFLICT')
        batch=self.manager.execute_supplement(preview)
        self.assertEqual(batch.actions,[])
        self.assertEqual((self.source/'IMG.jpg').read_bytes(),b'same')
        self.assertEqual((self.dest/'img.JPG').read_bytes(),b'same')

    def test_case_variant_created_after_preview_is_rejected(self):
        source=self.source/'IMG.jpg'
        source.write_bytes(b'photo')
        preview=self.manager.preview_supplement()
        self.assertEqual(preview[0][1],'TO_RIGHT')
        (self.dest/'img.JPG').write_bytes(b'external')
        self.assertTrue(self.manager._casefold_path_conflict(self.dest,'IMG.jpg'))
        with self.assertRaises(RaceConditionError):
            self.manager.execute_supplement(preview)
        self.assertEqual((self.dest/'img.JPG').read_bytes(),b'external')
        self.assertEqual(source.read_bytes(),b'photo')

    def test_nested_directory_case_difference_is_conflict(self):
        left=self.source/'Album'/'IMG.jpg'
        right=self.dest/'album'/'IMG.jpg'
        left.parent.mkdir();right.parent.mkdir()
        left.write_bytes(b'same');right.write_bytes(b'same')
        preview=self.manager.preview_supplement()
        self.assertEqual(preview[0][1],'CONFLICT')

    def test_exact_case_supplement_still_copies_safely(self):
        source=self.source/'normal.jpg'
        source.write_bytes(b'photo')
        preview=self.manager.preview_supplement()
        self.assertEqual(preview[0][1],'TO_RIGHT')
        batch=self.manager.execute_supplement(preview)
        self.assertEqual(len(batch.actions),1)
        self.assertEqual((self.dest/'normal.jpg').read_bytes(),b'photo')

    def test_exact_case_identical_file_is_not_actionable(self):
        (self.source/'same.jpg').write_bytes(b'same')
        (self.dest/'same.jpg').write_bytes(b'same')
        preview=self.manager.preview_supplement()
        self.assertEqual(preview[0][1],'IDENTICAL')
        batch=self.manager.execute_supplement(preview)
        self.assertEqual(batch.actions,[])


if __name__=='__main__':
    unittest.main()
