import unittest,tempfile
from pathlib import Path
from auto_dedup import plan_duplicates,recycle_duplicates
class TestAutoDedup(unittest.TestCase):
    def test_keep_and_recycle(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve(); main=root/'main';main.mkdir();a=main/'a.jpg';b=root/'b.jpg';c=root/'c.jpg'
            for p in (a,b):p.write_bytes(b'abc')
            c.write_bytes(b'xyz');plan=plan_duplicates([b,c,a],main)
            self.assertEqual(len(plan),1);self.assertEqual(plan[0][1],a)
            moved,errors=recycle_duplicates(plan,lambda p:Path(p).unlink());self.assertEqual(moved,[b]);self.assertFalse(errors);self.assertTrue(a.exists());self.assertTrue(c.exists())
    def test_changed_keeper_and_backend_failure(self):
        with tempfile.TemporaryDirectory() as d:
            a=Path(d)/'a.jpg';b=Path(d)/'b.jpg';a.write_bytes(b'x');b.write_bytes(b'x');plan=plan_duplicates([a,b],d)
            def fail(p):raise OSError('unsupported')
            self.assertEqual(len(recycle_duplicates(plan,fail)[1]),1);self.assertTrue(b.exists())
            a.write_bytes(b'y');self.assertEqual(len(recycle_duplicates(plan,lambda p:self.fail('unsafe'))[1]),1);self.assertTrue(b.exists())
    def test_cancel_keeps_remaining(self):
        from threading import Event
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve();paths=[root/f'{i}.jpg' for i in range(4)]
            for p in paths:p.write_bytes(b'same')
            plan=plan_duplicates(paths,root);cancel=Event();updates=[]
            def trash(p):Path(p).unlink();cancel.set()
            moved,errors=recycle_duplicates(plan,trash,cancel=cancel,progress=lambda *a:updates.append(a))
            self.assertEqual(len(moved),1);self.assertEqual(len(errors),2);self.assertTrue(paths[0].exists());self.assertEqual(sum(p.exists() for p in paths),3);self.assertEqual(updates[-1][:2],(3,3))
    def test_replacement_after_hash_rejected(self):
        from unittest.mock import patch
        from organize import checked_file
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve();a=root/'a.jpg';b=root/'b.jpg';a.write_bytes(b'same');b.write_bytes(b'same');plan=plan_duplicates([a,b],root)
            def changed(p,digest):
                checked_file(p,digest)
                if p==b:
                    replacement=root/'new';replacement.write_bytes(b'new');replacement.replace(b)
            with patch('auto_dedup.checked_file',side_effect=changed):
                moved,errors=recycle_duplicates(plan,lambda p:self.fail('must not recycle replacement'))
            self.assertEqual(moved,[]);self.assertEqual(len(errors),1);self.assertEqual(b.read_bytes(),b'new')
