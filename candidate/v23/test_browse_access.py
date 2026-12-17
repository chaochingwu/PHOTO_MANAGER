import errno, os, tempfile, unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch
from library_scan import scan_files, scan_import_sources

class BrowseAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()/'source';self.root.mkdir()
        self.denied=self.root/'System Volume Information';self.denied.mkdir()
        self.good=self.root/'Photos';self.good.mkdir();self.photo=self.good/'test.jpg';self.photo.write_bytes(b'original')
        self.top=self.root/'top.jpg';self.top.write_bytes(b'top')
        self.real=os.scandir
    def deny_child(self,path):
        if Path(path)==self.denied:raise PermissionError(errno.EACCES,'denied',str(path))
        return self.real(path)
    def test_recursive_browse_continues(self):
        skipped=[];cache={}
        with patch('library_scan.os.scandir',side_effect=self.deny_child):
            self.assertEqual(set(scan_files(self.root,True,skipped=skipped,stat_cache=cache)),{self.top,self.photo})
        self.assertEqual(skipped,[self.denied]);self.assertEqual(set(cache),{str(self.top),str(self.photo)})
        self.assertEqual(self.photo.read_bytes(),b'original')
    def test_strict_scan_unchanged(self):
        with patch('library_scan.os.scandir',side_effect=self.deny_child):
            with self.assertRaises(PermissionError):scan_files(self.root,True)
    def test_import_fails_closed(self):
        dst=self.root.parent/'dest';dst.mkdir()
        with patch('library_scan.os.scandir',side_effect=self.deny_child):
            with self.assertRaises(PermissionError):scan_import_sources([self.root],dst,{'.jpg'})
        self.assertEqual(list(dst.iterdir()),[])
    def test_denied_root_is_error(self):
        with patch('library_scan.os.scandir',side_effect=self.deny_child):
            with self.assertRaises(PermissionError):scan_files(self.denied,True,skipped=[])
    def test_nonrecursive_does_not_open_child(self):
        with patch('library_scan.os.scandir',side_effect=self.deny_child):
            self.assertEqual(scan_files(self.root,skipped=[]),[self.top])
    def test_denied_stat_continues(self):
        real=self.real
        class Entry:
            def __init__(self,e):self.name=e.name;self.path=e.path;self.e=e
            def stat(self,**kw):
                if self.name=='System Volume Information':raise PermissionError(errno.EACCES,'denied')
                return self.e.stat(**kw)
        class Iter:
            def __init__(self,p):self.it=real(p)
            def __enter__(self):return self
            def __exit__(self,*a):self.it.close()
            def __next__(self):return Entry(next(self.it))
        skipped=[]
        with patch('library_scan.os.scandir',side_effect=Iter):
            self.assertEqual(set(scan_files(self.root,True,skipped=skipped)),{self.top,self.photo})
        self.assertEqual(skipped,[self.denied])
    def test_other_io_error_not_hidden(self):
        def broken(p):
            if Path(p)==self.denied:raise OSError(errno.EIO,'device failure')
            return self.real(p)
        with patch('library_scan.os.scandir',side_effect=broken):
            with self.assertRaises(OSError):scan_files(self.root,True,skipped=[])
    def test_callback_permission_error_not_hidden(self):
        def callback(*args):raise PermissionError('callback failure')
        with self.assertRaises(PermissionError):scan_files(self.root,True,skipped=[],progress=callback)
    def test_cancel_not_hidden(self):
        event=Event()
        with self.assertRaisesRegex(ValueError,'取消'):scan_files(self.root,True,skipped=[],cancel=event,progress=lambda *a:event.set())
