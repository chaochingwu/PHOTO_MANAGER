import tempfile, threading, unittest
from pathlib import Path
from unittest.mock import patch
from iphone_usb import IPhoneUSB, publish_staged_media
from test_iphone_usb import FakeBridge
from import_export import ImportExportManager
from safe_file_engine import SafeFileEngine, SafetyError, compute_sha256
from organize import native_move

class NativePublishTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name);self.stage=self.root/'stage'; self.dest=self.root/'dest';self.stage.mkdir();self.dest.mkdir(); self.usb=IPhoneUSB(FakeBridge());self.device=self.usb.devices()[0];self.items=self.usb.scan(self.device)
        self.paths,self.groups,self.hashes=self.usb.stage(self.device,self.items,self.stage,self.dest,native_publish=True)
        self.manager=ImportExportManager(self.dest,SafeFileEngine(self.root/'ops'),lambda p,i,d:p.name)
    def tearDown(self):self.tmp.cleanup()
    def publish(self,**kw):return publish_staged_media(self.manager,self.paths,self.groups,self.hashes,self.stage,**kw)
    def test_native_publish_no_recopy_no_date_and_pair(self):
        ino={p:p.stat().st_ino for p in self.paths}
        with patch.object(self.manager.engine,'safe_copy_or_overwrite',side_effect=AssertionError('no copy')),patch('import_export.read_exif_date',side_effect=AssertionError('no EXIF')):
            done,hits=self.publish()
        self.assertEqual(len(done),3);self.assertFalse(hits);self.assertEqual(done[0].dest.stem,done[1].dest.stem)
        for a in done:self.assertFalse(a.source.exists());self.assertEqual(a.dest.stat().st_ino,ino[a.source]);self.assertEqual(compute_sha256(a.dest),self.hashes[a.source])
    def test_existing_same_size_different_content_preserved(self):
        old=self.dest/'IMG_001.HEIC';old.write_bytes(b'zzzz');done,hits=self.publish();self.assertFalse(hits);self.assertEqual(old.read_bytes(),b'zzzz');self.assertEqual(len(done),3)
    def test_cancel_before_publish_preserves_all(self):
        cancel=threading.Event();cancel.set()
        with self.assertRaises(SafetyError):self.publish(cancel=cancel)
        self.assertTrue(all(p.exists() for p in self.paths));self.assertFalse(list(self.dest.iterdir()))
    def test_modified_staging_rejected(self):
        self.paths[-1].write_bytes(b'z'*self.paths[-1].stat().st_size)
        with self.assertRaises(SafetyError):self.publish()
        self.assertFalse(list(self.dest.iterdir()))
    def test_pair_failure_rolls_back(self):
        def move(src,dst,identity):
            if src==self.paths[1]:raise OSError('injected failure')
            return native_move(src,dst,identity)
        with patch('organize.native_move',side_effect=move):
            with self.assertRaises(OSError):self.publish()
        self.assertTrue(all(p.exists() for p in self.paths));self.assertFalse(list(self.dest.iterdir()))
    def test_retry_skips_complete_pair(self):
        for p in self.paths[:2]:(self.dest/p.name).write_bytes(p.read_bytes())
        done,hits=self.publish();self.assertEqual(len(done),1);self.assertEqual(set(hits),set(self.paths[:2]));self.assertTrue(all(p.exists() for p in self.paths[:2]))
    def test_cancel_after_pair_keeps_pair(self):
        cancel=threading.Event()
        def progress(phase,n,total,name):
            if phase=='安全匯入':cancel.set()
        with self.assertRaises(SafetyError):self.publish(cancel=cancel,progress=progress)
        self.assertFalse(self.paths[0].exists());self.assertFalse(self.paths[1].exists());self.assertTrue(self.paths[2].exists());self.assertEqual(len(list(self.dest.iterdir())),2)
