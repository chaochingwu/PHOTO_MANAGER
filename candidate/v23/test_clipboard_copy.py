"""Clipboard operation regression, synthetic files only."""
import ast
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch
from clipboard_copy import copy_clipboard_files
from safe_file_engine import SafeFileEngine


class ClipboardCopyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        self.src=self.root/'source'; self.dst=self.root/'dest'
        self.src.mkdir(); self.dst.mkdir()
        self.a=self.src/'a.jpg'; self.b=self.src/'b.jpg'
        self.a.write_bytes(b'photo-a'); self.b.write_bytes(b'photo-b')
        self.engine=SafeFileEngine(self.root/'state')

    def test_normal_copy_preserves_source_and_bytes(self):
        done,stop=copy_clipboard_files([self.a,self.b],self.dst,self.engine)
        self.assertEqual(done,[self.dst/'a.jpg',self.dst/'b.jpg'])
        self.assertFalse(stop)
        for p in (self.a,self.b):
            self.assertEqual(p.read_bytes(),(self.dst/p.name).read_bytes())

    def test_preflight_collision_does_not_publish_first_file(self):
        collision=self.dst/'B.JPG'; collision.write_bytes(b'existing')
        with self.assertRaises(FileExistsError):
            copy_clipboard_files([self.a,self.b],self.dst,self.engine)
        self.assertEqual(list(self.dst.iterdir()),[collision])
        self.assertEqual(collision.read_bytes(),b'existing')

    def test_partial_write_failure_retains_verified_prefix(self):
        import shutil
        original=shutil.copy2
        def broken(src,dst,*args,**kwargs):
            if Path(src).name=='b.jpg':
                Path(dst).write_bytes(b'partial')
                raise OSError('injected write failure')
            return original(src,dst,*args,**kwargs)
        with patch('safe_file_engine.shutil.copy2',side_effect=broken):
            done,stop=copy_clipboard_files([self.a,self.b],self.dst,self.engine)
        self.assertEqual(done,[self.dst/'a.jpg'])
        self.assertIn('injected write failure',stop)
        self.assertEqual(list(self.dst.iterdir()),done)
        self.assertEqual(done[0].read_bytes(),b'photo-a')
        self.assertEqual(self.b.read_bytes(),b'photo-b')

    def test_destination_race_preserves_external_file(self):
        original=self.engine.safe_copy_or_overwrite
        def race(src,dst,**kwargs):
            if src==self.b:dst.write_bytes(b'external')
            return original(src,dst,**kwargs)
        with patch.object(self.engine,'safe_copy_or_overwrite',side_effect=race):
            done,stop=copy_clipboard_files([self.a,self.b],self.dst,self.engine)
        self.assertEqual(done,[self.dst/'a.jpg'])
        self.assertTrue(stop)
        self.assertEqual((self.dst/'b.jpg').read_bytes(),b'external')
        self.assertEqual(self.b.read_bytes(),b'photo-b')

    def test_cancel_at_file_boundary(self):
        cancel=Event(); original=self.engine.safe_copy_or_overwrite
        def copy(src,dst,**kwargs):
            result=original(src,dst,**kwargs);cancel.set();return result
        with patch.object(self.engine,'safe_copy_or_overwrite',side_effect=copy):
            done,stop=copy_clipboard_files([self.a,self.b],self.dst,self.engine,cancel=cancel)
        self.assertEqual(done,[self.dst/'a.jpg'])
        self.assertIn('已取消',stop)
        self.assertFalse((self.dst/'b.jpg').exists())

    def test_gui_uses_operation_worker(self):
        tree=ast.parse(Path(__file__).with_name('main.py').read_text(encoding='utf-8'))
        browser=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Browser')
        method=next(n for n in browser.body if isinstance(n,ast.FunctionDef) and n.name=='paste_file_clipboard')
        src=ast.unparse(method)
        self.assertIn('self._rename_work(lambda: copy_clipboard_files(',src)
        self.assertNotIn('copyfileobj',src)
        self.assertNotIn('.unlink(',src)
