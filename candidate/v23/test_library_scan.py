import unittest,tempfile
from pathlib import Path
from library_scan import scan_files,recycle_files,removal_ranges
class LibraryTests(unittest.TestCase):
    def test_recursive(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'a').mkdir();(p/'a'/'x.JPG').touch();(p/'b').mkdir();(p/'b'/'x.JPG').touch();(p/'root.MOV').touch();(p/'.PHOTO_MANAGER_RECOVERY').mkdir();(p/'.PHOTO_MANAGER_RECOVERY'/'hidden.jpg').touch()
            self.assertEqual(len(scan_files(p)),1);self.assertEqual(len(scan_files(p,True)),3)
    def test_recycle_partial(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'a';q=Path(d)/'b';p.touch();q.touch()
            def trash(s):
                if s==str(q):raise OSError('unavailable')
            done,errors=recycle_files([p,q],trash);self.assertEqual(done,[p]);self.assertEqual(errors[0][0],q);self.assertTrue(q.exists())
    def test_preflight(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'a';p.touch();calls=[]
            with self.assertRaises(ValueError):recycle_files([p,Path(d)/'missing'],calls.append)
            self.assertEqual(calls,[])

    def test_scan_skips_links_recovery_and_nonfiles(self):
        import os
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'a').mkdir();(root/'a'/'photo.JPG').write_bytes(b'a')
            (root/'root.jpg').write_bytes(b'b');(root/'.PHOTO_MANAGER_RECOVERY').mkdir();(root/'.PHOTO_MANAGER_RECOVERY'/'hidden.jpg').touch()
            try:
                (root/'file-link.jpg').symlink_to(root/'root.jpg');(root/'dir-link').symlink_to(root/'a',target_is_directory=True)
            except OSError:pass # Windows runner may not grant link creation.
            if hasattr(os,'mkfifo'):os.mkfifo(root/'pipe.jpg')
            self.assertEqual(set(scan_files(root,True)),{root/'a'/'photo.JPG',root/'root.jpg'})
            self.assertEqual(scan_files(root),[root/'root.jpg'])
    def test_scan_progress_cancel(self):
        from threading import Event
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'a.jpg').touch();(p/'b.jpg').touch();c=Event()
            with self.assertRaisesRegex(ValueError,'取消'):
                scan_files(p,True,cancel=c,progress=lambda *_:c.set())

    def test_scan_stat_cache_reuses_metadata(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);a=root/'a.jpg';a.write_bytes(b'abc');stats={}
            self.assertEqual(scan_files(root,stat_cache=stats),[a])
            self.assertEqual(stats[str(a)],(3,a.stat().st_mtime))

    def test_batch_removal_ranges(self):
        keys=list(range(100000))
        removed=set(range(100,2525)) | {0,99999}
        self.assertEqual(removal_ranges(keys,removed),[(99999,1),(100,2425),(0,1)])
        for first,count in removal_ranges(keys,removed):
            del keys[first:first+count]
        self.assertEqual(keys,[i for i in range(100000) if i not in removed])
        self.assertEqual(removal_ranges([],removed),[])
        self.assertEqual(removal_ranges([0,1,2],{0,1,2}),[(0,3)])
        self.assertEqual(removal_ranges([0,1,2],set()),[])

    def test_cancel_before_or_during_preflight_accounts_for_every_file(self):
        from threading import Event
        with tempfile.TemporaryDirectory() as d:
            paths=[Path(d)/f'{i}.jpg' for i in range(5)]
            for p in paths:p.write_bytes(p.name.encode())
            for stop_at in (0,2,5):
                cancel=Event();calls=[]
                def report(n,total,path):
                    if n==stop_at:cancel.set()
                done,errors=recycle_files(paths+[paths[0]],calls.append,cancel=cancel,preflight_progress=report)
                self.assertEqual(done,[])
                self.assertEqual([p for p,_ in errors],paths)
                self.assertFalse(calls)
                self.assertTrue(all(p.read_bytes()==p.name.encode() for p in paths))

    def test_partial_cancel_and_preserve_remaining_bytes(self):
        from threading import Event
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);dest=root/'recycled';dest.mkdir()
            paths=[root/f'{i}.jpg' for i in range(5)]
            for p in paths:p.write_bytes(p.name.encode())
            cancel=Event()
            def recycle(path):
                p=Path(path);p.rename(dest/p.name);cancel.set()
            done,errors=recycle_files(paths,recycle,cancel=cancel)
            self.assertEqual(done,paths[:1])
            self.assertEqual([p for p,_ in errors],paths[1:])
            self.assertEqual((dest/paths[0].name).read_bytes(),paths[0].name.encode())
            self.assertTrue(all(p.read_bytes()==p.name.encode() for p in paths[1:]))
