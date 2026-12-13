import unittest,tempfile
from pathlib import Path
from folder_sync import FolderSyncManager
from safe_file_engine import SafeFileEngine, RaceConditionError, VerificationError
class SupplementTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
  root=Path(self.tmp.name); self.a=root/'a';self.b=root/'b';self.a.mkdir();self.b.mkdir();self.e=SafeFileEngine(root/'state');self.m=FolderSyncManager(self.a,self.b,self.e)
 def test_two_way(self):
  (self.a/'a.jpg').write_bytes(b'a');(self.b/'b.jpg').write_bytes(b'b');(self.a/'c.jpg').write_bytes(b'1');(self.b/'c.jpg').write_bytes(b'2')
  p=self.m.preview_supplement();self.assertEqual(len(self.m.execute_supplement(p).actions),2)
  self.assertEqual((self.a/'b.jpg').read_bytes(),b'b');self.assertEqual((self.b/'a.jpg').read_bytes(),b'a');self.assertEqual((self.b/'c.jpg').read_bytes(),b'2')
  self.assertEqual(len(self.m.execute_supplement(self.m.preview_supplement()).actions),0)
 def test_stale_preview(self):
  (self.a/'a.jpg').write_bytes(b'a');p=self.m.preview_supplement();(self.b/'a.jpg').write_bytes(b'b')
  with self.assertRaises(RaceConditionError): self.m.execute_supplement(p)
  self.assertEqual((self.b/'a.jpg').read_bytes(),b'b')
 def test_overlap(self):
  with self.assertRaises(VerificationError): FolderSyncManager(self.a,self.a/'child',self.e)
 def test_undo_modified(self):
  (self.a/'a.jpg').write_bytes(b'a');b=self.m.execute_supplement(self.m.preview_supplement());(self.b/'a.jpg').write_bytes(b'changed')
  with self.assertRaises(RaceConditionError): self.m.undo(b.batch_id)
  self.assertEqual((self.b/'a.jpg').read_bytes(),b'changed')
