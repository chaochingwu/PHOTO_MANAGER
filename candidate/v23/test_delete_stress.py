"""Synthetic filesystem tests only; no actual user files or permanent deletion."""
import tempfile, threading, time, unittest
from pathlib import Path
from unittest.mock import patch
from library_scan import recycle_files

class DeleteStress(unittest.TestCase):
    def stress(self,n):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/'source';src.mkdir();out=root/'recycled';out.mkdir()
            paths=[src/f'{i:05d}.jpg' for i in range(n)]
            for p in paths:p.write_bytes(b'test')
            start=time.monotonic();events=[]
            with patch('builtins.open',side_effect=AssertionError('unexpected read')):
                done,errors=recycle_files(paths,lambda p:Path(p).rename(out/Path(p).name),progress=lambda *args:events.append(args))
            elapsed=time.monotonic()-start
            self.assertEqual(len(done),n);self.assertFalse(errors);self.assertFalse(list(src.iterdir()));self.assertEqual(len(list(out.iterdir())),n);self.assertEqual(events[-1][:2],(n,n))
            print(f'DELETE_STRESS count={n} elapsed={elapsed:.3f}s PASS (synthetic rename, not native recycle)',flush=True)
    def test_100(self):self.stress(100)
    def test_1000(self):self.stress(1000)
    def test_10000(self):self.stress(10000)
    def test_cancel_preserves_remaining(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);out=root/'recycled';out.mkdir();paths=[root/f'{i}.jpg' for i in range(10)];cancel=threading.Event()
            for p in paths:p.write_bytes(b'original')
            def trash(p):
                Path(p).rename(out/Path(p).name)
                if Path(p).name=='2.jpg':cancel.set()
            done,errors=recycle_files(paths,trash,cancel=cancel)
            self.assertEqual(len(done),3);self.assertEqual(len(errors),7);self.assertTrue(all(p.read_bytes()==b'original' for p in paths[3:]))
    def test_detach_and_replacement_stops_batch(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/'source';src.mkdir();out=root/'recycled';out.mkdir();paths=[src/f'{i}.jpg' for i in range(3)]
            for p in paths:p.write_bytes(b'original')
            def trash(p):
                Path(p).rename(out/Path(p).name)
                src.rename(root/'detached');src.mkdir();(src/'1.jpg').write_bytes(b'replacement')
            done,errors=recycle_files(paths,trash)
            self.assertEqual(done,paths[:1]);self.assertEqual(len(errors),2);self.assertEqual((src/'1.jpg').read_bytes(),b'replacement');self.assertEqual((root/'detached'/'1.jpg').read_bytes(),b'original')
    def test_locked_file_continues_and_preserves_original(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);out=root/'recycled';out.mkdir();paths=[root/f'{i}.jpg' for i in range(3)]
            for p in paths:p.write_bytes(b'original')
            def trash(p):
                if Path(p)==paths[1]:raise PermissionError('locked')
                Path(p).rename(out/Path(p).name)
            done,errors=recycle_files(paths,trash)
            self.assertEqual(done,[paths[0],paths[2]]);self.assertEqual(len(errors),1);self.assertEqual(paths[1].read_bytes(),b'original')

    def test_replaced_file_after_preflight_kept(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/'a.jpg';p.write_bytes(b'original');calls=[]
            def progress(n,total,path):
                if path==p:
                    p.rename(root/'old.jpg');p.write_bytes(b'replacement')
            done,errors=recycle_files([p],calls.append,progress=progress)
            self.assertFalse(done);self.assertFalse(calls);self.assertEqual(len(errors),1)
            self.assertEqual(p.read_bytes(),b'replacement');self.assertEqual((root/'old.jpg').read_bytes(),b'original')

    def test_cancel_in_progress_before_recycle(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'a.jpg';p.write_bytes(b'original');c=threading.Event();calls=[]
            done,errors=recycle_files([p],calls.append,cancel=c,progress=lambda *_:c.set())
            self.assertFalse(done);self.assertFalse(calls);self.assertEqual(len(errors),1);self.assertEqual(p.read_bytes(),b'original')
