import tempfile, threading, unittest, os
from pathlib import Path
from unittest.mock import patch
from folder_backup import backup

class BackupTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name);self.a=self.root/'a';self.b=self.root/'b';self.a.mkdir();self.b.mkdir()
    def test_first_incremental_and_extra(self):
        (self.a/'sub').mkdir();(self.a/'empty').mkdir();(self.a/'sub'/'file.txt').write_bytes(b'hello');(self.b/'extra').write_bytes(b'extra')
        r=backup(self.a,self.b);self.assertEqual(r.copied,1);self.assertFalse(r.errors)
        self.assertTrue((self.b/'empty').is_dir());self.assertEqual((self.b/'sub'/'file.txt').read_bytes(),b'hello')
        r=backup(self.a,self.b);self.assertEqual((r.copied,r.identical),(0,1));self.assertEqual((self.b/'extra').read_bytes(),b'extra');self.assertFalse((self.a/'extra').exists())
    def test_conflict_and_rerun(self):
        (self.a/'x.jpg').write_bytes(b'new');(self.b/'x.jpg').write_bytes(b'old')
        r=backup(self.a,self.b);self.assertEqual((r.copied,r.versioned),(1,1));self.assertEqual((self.b/'x.jpg').read_bytes(),b'old');self.assertEqual((self.b/'x (備份 1).jpg').read_bytes(),b'new')
        r=backup(self.a,self.b);self.assertEqual((r.copied,r.identical),(0,1));self.assertEqual(len(list(self.b.iterdir())),2)
    def test_reserved_name(self):
        (self.a/'x.jpg').write_bytes(b'new');(self.a/'x (備份 1).jpg').write_bytes(b'original');(self.b/'x.jpg').write_bytes(b'old')
        r=backup(self.a,self.b);self.assertFalse(r.errors);self.assertEqual((self.b/'x (備份 1).jpg').read_bytes(),b'original');self.assertEqual((self.b/'x (備份 2).jpg').read_bytes(),b'new')
    def test_overlap_and_internal(self):
        child=self.a/'child';child.mkdir()
        for dst in (self.a,child):
            with self.assertRaises(ValueError):backup(self.a,dst)
        with self.assertRaises(ValueError):backup(self.a,self.b,excluded=(child,))
    def test_cancel(self):
        for i in range(3):(self.a/f'{i}.txt').write_bytes(b'a')
        c=threading.Event()
        r=backup(self.a,self.b,cancel=c,progress=lambda n,t,p:c.set() if n==1 else None)
        self.assertTrue(r.stopped);self.assertEqual(r.copied,1);self.assertEqual(len(list(self.b.iterdir())),1)
    def test_detach(self):
        (self.a/'a').write_bytes(b'a');(self.a/'b').write_bytes(b'b')
        def progress(n,t,p):
            if n==1 and self.b.exists() and not (self.root/'old').exists():self.b.rename(self.root/'old');self.b.mkdir()
        r=backup(self.a,self.b,progress=progress);self.assertTrue(r.stopped);self.assertEqual(r.copied,1);self.assertFalse(list(self.b.iterdir()))
    def test_copy_failure_keeps_source(self):
        (self.a/'a').write_bytes(b'a')
        with patch('folder_backup.os.fsync',side_effect=OSError('disk failure')):r=backup(self.a,self.b)
        self.assertEqual(len(r.errors),1);self.assertFalse(list(self.b.iterdir()));self.assertEqual((self.a/'a').read_bytes(),b'a')
    def test_no_silent_overwrite(self):
        (self.a/'a').write_bytes(b'a')
        real=os.rename if os.name=='nt' else os.link
        def race(a,b):Path(b).write_bytes(b'external');return real(a,b)
        with patch('folder_backup.os.rename' if os.name=='nt' else 'folder_backup.os.link',side_effect=race):r=backup(self.a,self.b)
        self.assertEqual(len(r.errors),1);self.assertEqual((self.b/'a').read_bytes(),b'external');self.assertEqual(len(list(self.b.iterdir())),1)
    def test_same_size_different(self):
        (self.a/'a').write_bytes(b'aa');(self.b/'a').write_bytes(b'bb')
        r=backup(self.a,self.b);self.assertEqual(r.versioned,1)
    def test_large_cancel_during_stream(self):
        (self.a/'a').write_bytes(b'a'*(3*1024*1024));c=threading.Event()
        real=os.fsync
        def cancel(fd):real(fd);c.set()
        with patch('folder_backup.os.fsync',side_effect=cancel):r=backup(self.a,self.b,cancel=c)
        self.assertTrue(r.stopped);self.assertFalse(list(self.b.iterdir()));self.assertEqual((self.a/'a').stat().st_size,3*1024*1024)
