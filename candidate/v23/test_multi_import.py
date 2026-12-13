import tempfile, unittest
from pathlib import Path
from library_scan import scan_import_sources
from import_export import ImportExportManager
from safe_file_engine import SafeFileEngine

class MultiImport(unittest.TestCase):
    def test_multiple_nested_sources_once(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve(); a=root/'a'; b=root/'b'; dst=root/'dst'; sub=a/'sub'
            for p in (sub,b,dst):p.mkdir(parents=True)
            (sub/'IMG_1.HEIC').write_bytes(b'image'); (sub/'IMG_1.MOV').write_bytes(b'video'); (b/'IMG_1.HEIC').write_bytes(b'other');(b/'skip.txt').write_bytes(b'excluded')
            sources=scan_import_sources([sub,b,a,b],dst,{'.heic','.mov'})
            self.assertEqual(set(sources),{sub/'IMG_1.HEIC',sub/'IMG_1.MOV',b/'IMG_1.HEIC'});self.assertEqual(len(sources),3)
            manager=ImportExportManager(dst,SafeFileEngine(root/'state'),lambda p,i,date:p.name)
            plan=manager.preview_import(sources);results=manager.execute_import(plan)
            self.assertEqual(len(results),3)
            self.assertEqual({p.read_bytes() for p in dst.iterdir()},{b'image',b'video',b'other'})
            self.assertTrue(all(p.exists() for p in sources))
    def test_reject_overlapping_destination_before_scan(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve();src=root/'src';dst=src/'dst';other=root/'other';dst.mkdir(parents=True);other.mkdir()
            from unittest.mock import patch
            with patch('library_scan.scan_files',side_effect=AssertionError('scan before root validation')):
                with self.assertRaises(ValueError):scan_import_sources([other,src],dst,{'.jpg'})
                with self.assertRaises(ValueError):scan_import_sources([dst],src,{'.jpg'})

    def test_cancel_scan_and_extension_selection(self):
        import threading
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve();src=root/'src';dst=root/'dst';src.mkdir();dst.mkdir()
            for name in ('a.jpg','b.mov','c.png'):(src/name).write_bytes(b'x')
            self.assertEqual(scan_import_sources([src],dst,{'.jpg'}),[src/'a.jpg'])
            cancel=threading.Event()
            with self.assertRaises(ValueError):scan_import_sources([src],dst,{'.jpg'},cancel=cancel,progress=lambda *args:cancel.set())
            self.assertEqual(len(list(src.iterdir())),3);self.assertFalse(list(dst.iterdir()))
    def test_cancel_preview_and_preflight_no_publication(self):
        import threading
        from safe_file_engine import SafetyError
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve();src=root/'src';dst=root/'dst';src.mkdir();dst.mkdir()
            paths=[src/'a.jpg',src/'b.jpg']
            for p in paths:p.write_bytes(b'x')
            manager=ImportExportManager(dst,SafeFileEngine(root/'state'),lambda p,i,date:p.name)
            cancel=threading.Event()
            with self.assertRaises(SafetyError):manager.preview_import(paths,cancel=cancel,progress=lambda *args:cancel.set())
            self.assertFalse(list(dst.iterdir()))
            plan=manager.preview_import(paths);cancel.clear()
            with self.assertRaises(SafetyError):manager.execute_import(plan,cancel=cancel,progress=lambda *args:cancel.set())
            self.assertFalse(list(dst.iterdir()));self.assertTrue(all(p.exists() for p in paths))
    def test_cancel_duplicate_plan_and_hash(self):
        import threading
        from safe_file_engine import SafetyError,compute_sha256
        from auto_dedup import plan_duplicates
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve();paths=[root/'a.jpg',root/'b.jpg']
            for p in paths:p.write_bytes(b'x'*1024)
            cancel=threading.Event()
            with self.assertRaises(SafetyError):plan_duplicates(paths,root,cancel=cancel,progress=lambda *args:cancel.set())
            with self.assertRaises(SafetyError):compute_sha256(paths[0],cancel=cancel)
            self.assertTrue(all(p.exists() for p in paths))
