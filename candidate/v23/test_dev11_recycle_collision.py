import tempfile, unittest
from pathlib import Path
from threading import Event
from library_scan import recycle_files

class RecycleCollisionTests(unittest.TestCase):
    def test_retry_success(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'photo.jpg';p.write_bytes(b'original');calls=[]
            def trash(raw):
                calls.append(raw)
                if len(calls)==1:raise OSError('The file exists.')
                Path(raw).rename(p.with_suffix('.recycled'))
            done,err=recycle_files([p],trash)
            self.assertEqual(done,[p]);self.assertFalse(err)
            self.assertEqual(len(calls),2)
            self.assertEqual(p.with_suffix('.recycled').read_bytes(),b'original')
    def test_persistent_collision_retains_original(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'photo.jpg';p.write_bytes(b'original');calls=[]
            def trash(raw):
                calls.append(raw);raise FileExistsError('collision')
            done,err=recycle_files([p],trash)
            self.assertFalse(done);self.assertEqual(len(err),1)
            self.assertEqual(len(calls),2);self.assertEqual(p.read_bytes(),b'original')
    def test_changed_source_never_retried(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'photo.jpg';p.write_bytes(b'original');calls=[]
            def trash(raw):
                calls.append(raw);p.write_bytes(b'replaced-content')
                raise OSError('The file exists.')
            done,err=recycle_files([p],trash)
            self.assertFalse(done);self.assertEqual(len(err),1)
            self.assertEqual(len(calls),1);self.assertEqual(p.read_bytes(),b'replaced-content')
    def test_cancel_never_retries(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'photo.jpg';p.write_bytes(b'original');calls=[];stop=Event()
            def trash(raw):
                calls.append(raw);stop.set();raise OSError('The file exists.')
            done,err=recycle_files([p],trash,cancel=stop)
            self.assertFalse(done);self.assertEqual(len(err),1)
            self.assertEqual(len(calls),1);self.assertEqual(p.read_bytes(),b'original')
