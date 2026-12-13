import tempfile, unittest
from pathlib import Path
from library_scan import recycle_files
class RecycleTests(unittest.TestCase):
    def test_one_failure_does_not_remove_original(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'one.jpg';p.write_bytes(b'original')
            def fail(_):raise OSError('unavailable')
            done,err=recycle_files([p],fail)
            self.assertEqual(done,[]);self.assertEqual(len(err),1);self.assertEqual(p.read_bytes(),b'original')
    def test_300_no_content_reads(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);out=root/'recycled';out.mkdir();paths=[]
            for i in range(300):
                p=root/f'{i}.jpg';p.write_bytes(str(i).encode());paths.append(p)
            with patch('builtins.open',side_effect=AssertionError('unexpected read')):
                done,errors=recycle_files(paths,lambda p:Path(p).rename(out/Path(p).name))
            self.assertEqual(len(done),300);self.assertEqual(errors,[]);self.assertEqual(len(list(out.iterdir())),300)
