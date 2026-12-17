import os, tempfile, threading, unittest, ast
from pathlib import Path
from unittest.mock import patch
from folder_backup import backup, _identity, _snapshot

class BackupHotfixTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name).resolve();self.a=self.root/'source';self.b=self.root/'backup';self.a.mkdir();self.b.mkdir()
    def test_phases_metrics_and_byte_integrity(self):
        (self.a/'x.jpg').write_bytes(b'xyz'*1000);phases=[]
        result=backup(self.a,self.b,phase_progress=lambda *v:phases.append(v))
        self.assertFalse(result.errors);self.assertEqual(result.copied_bytes,3000)
        self.assertEqual((self.a/'x.jpg').read_bytes(),(self.b/'x.jpg').read_bytes())
        self.assertEqual(phases[0][:3],('掃描來源',0,0));self.assertEqual(phases[-1][:3],('比對／備份',1,1))
        self.assertGreaterEqual(result.elapsed_seconds,result.scan_seconds+result.transfer_seconds-1e-8)
        second=backup(self.a,self.b);self.assertEqual((second.identical,second.compared_bytes),(1,6000))
    def test_equal_size_and_time_not_identity(self):
        a=self.a/'x';b=self.b/'x';a.write_bytes(b'abc');b.write_bytes(b'xyz');st=a.stat();os.utime(b,ns=(st.st_atime_ns,st.st_mtime_ns))
        result=backup(self.a,self.b);self.assertEqual((result.copied,result.versioned),(1,1));self.assertEqual(b.read_bytes(),b'xyz')
    def test_cancel_during_scan_no_publication(self):
        for i in range(300):(self.a/f'{i}.jpg').write_bytes(b'photo')
        event=threading.Event()
        def phase(name,n,total,p):
            if name=='掃描來源' and n>=256:event.set()
        r=backup(self.a,self.b,cancel=event,phase_progress=phase)
        self.assertTrue(r.stopped);self.assertEqual(r.copied,0);self.assertFalse(list(self.b.iterdir()))
    def test_symlink_ancestor_rejected(self):
        p=self.root/'linked'
        try:p.symlink_to(self.a,target_is_directory=True)
        except OSError:self.skipTest('symlink creation unavailable')
        (self.a/'x').write_bytes(b'content')
        with self.assertRaises(ValueError):_snapshot(p/'x')
        with self.assertRaises(ValueError):backup(p,self.b)
        self.assertFalse(list(self.b.iterdir()))
    def test_snapshot_missing_rejected(self):
        with self.assertRaises(FileNotFoundError):_snapshot(self.a/'missing')
        with self.assertRaises(FileNotFoundError):_identity(self.a/'missing')
    def test_hash_verification_still_required(self):
        (self.a/'x').write_bytes(b'abc')
        with patch('folder_backup._hash',return_value=b'wrong'):
            r=backup(self.a,self.b)
        self.assertEqual(r.copied,0);self.assertEqual(len(r.errors),1);self.assertFalse(list(self.b.iterdir()))
    def test_ui_contract(self):
        tree=ast.parse(Path(__file__).with_name('main.py').read_text(encoding='utf-8'))
        fn=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=='backup_folder')
        attributes={n.attr for n in ast.walk(fn) if isinstance(n,ast.Attribute)}
        self.assertIn('DontUseNativeDialog',attributes)
        self.assertTrue(any(isinstance(n,ast.keyword) and n.arg=='phase_progress' for n in ast.walk(fn)))
