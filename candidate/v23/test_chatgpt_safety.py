import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
import shutil,os,stat
from safe_file_engine import SafeFileEngine,SafetyError
class SafetyRegression(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root=Path(self.tmp.name); self.src=self.root/'source'; self.src.write_bytes(b'original'); self.dst=self.root/'dest'; self.engine=SafeFileEngine(self.root/'state')
 def test_late_collision(self):
  original=shutil.copy2
  def copy(*a,**k):
   result=original(*a,**k); self.dst.write_bytes(b'other user'); return result
  with patch('safe_file_engine.shutil.copy2',side_effect=copy):
   with self.assertRaises(FileExistsError): self.engine.safe_copy_or_overwrite(self.src,self.dst)
  self.assertEqual(self.dst.read_bytes(),b'other user')
 def test_same_file(self):
  with self.assertRaises(SafetyError): self.engine.safe_copy_or_overwrite(self.src,self.src,allow_overwrite=True)
 def test_symlink(self):
  self.dst.symlink_to(self.src)
  with self.assertRaises(SafetyError): self.engine.safe_copy_or_overwrite(self.src,self.dst)
 def test_capacity(self):
  with patch('safe_file_engine.shutil.disk_usage',return_value=shutil._ntuple_diskusage(100,100,0)):
   with self.assertRaises(SafetyError): self.engine.safe_copy_or_overwrite(self.src,self.dst)
  self.assertFalse(self.dst.exists())
 def test_writable_flush_and_readonly_source(self):
  original_mode=stat.S_IMODE(self.src.stat().st_mode)
  self.src.chmod(stat.S_IREAD)
  original_fsync=os.fsync
  def check_writable(fd):
   os.write(fd,b'')
   return original_fsync(fd)
  try:
   with patch('safe_file_engine.os.fsync',side_effect=check_writable):
    self.engine.safe_copy_or_overwrite(self.src,self.dst)
   self.assertEqual(self.dst.read_bytes(),b'original')
   self.assertFalse(self.src.stat().st_mode & stat.S_IWUSR)
  finally:
   self.src.chmod(original_mode)
