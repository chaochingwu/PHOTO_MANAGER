import tempfile, unittest
from pathlib import Path
from threading import Event
from folder_actions import create_child, checked_folder, folder_contents, plan_folder_copy, execute_folder_copy

class FolderActionsTests(unittest.TestCase):
    def test_create_and_no_collision(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);q=create_child(p,'旅行')
            self.assertTrue(q.is_dir());(q/'keep').write_bytes(b'keep')
            with self.assertRaises(FileExistsError):create_child(p,'旅行')
            self.assertEqual((q/'keep').read_bytes(),b'keep')
    def test_invalid_names(self):
        with tempfile.TemporaryDirectory() as t:
            for name in ('..','a/b','a\\b','CON.txt','LPT1','bad.','a\x00b','.photo_manager_recovery'):
                with self.subTest(name=name),self.assertRaises(ValueError):create_child(t,name)
            self.assertEqual(list(Path(t).iterdir()),[])
    def test_protected(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);internal=p/'internal';internal.mkdir()
            with self.assertRaises(ValueError):create_child(internal,'child',protected=(internal,))
            with self.assertRaises(ValueError):folder_contents(p,protected=(internal,))
            with self.assertRaises(ValueError):checked_folder(internal,protected=(internal,))
    def test_contents_and_cancel(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);(p/'sub').mkdir();(p/'sub'/'a').write_bytes(b'123');(p/'b').write_bytes(b'45')
            (p/'.photo_manager_recovery').mkdir();(p/'.photo_manager_recovery'/'ignore').write_bytes(b'ignored')
            self.assertEqual(folder_contents(p),(2,5))
            stop=Event();stop.set()
            with self.assertRaises(ValueError):folder_contents(p,cancel=stop)
    def test_links(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);(p/'real').mkdir()
            try:(p/'linked').symlink_to(p/'real',target_is_directory=True)
            except OSError:self.skipTest('symlink privilege unavailable')
            with self.assertRaises(Exception):create_child(p/'linked','child')
            self.assertEqual(list((p/'real').iterdir()),[])

class FolderCopyTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name);self.src=self.root/'source';self.dst=self.root/'destination';self.src.mkdir();self.dst.mkdir()
        (self.src/'sub').mkdir();(self.src/'empty').mkdir();(self.src/'sub'/'file.jpg').write_bytes(b'photo');(self.src/'notes.txt').write_bytes(b'notes')
    def test_copy_verified_and_preserves_empty_folder(self):
        target,result=execute_folder_copy(plan_folder_copy(self.src,self.dst))
        self.assertEqual((result.copied,result.total),(2,2));self.assertFalse(result.errors);self.assertFalse(result.stopped)
        self.assertTrue((target/'empty').is_dir());self.assertEqual((target/'sub'/'file.jpg').read_bytes(),b'photo');self.assertEqual((self.src/'sub'/'file.jpg').read_bytes(),b'photo')
    def test_self_descendant_and_collision(self):
        for dst in (self.src,self.src/'sub',self.root):
            with self.subTest(dst=dst),self.assertRaises((ValueError,FileExistsError)):plan_folder_copy(self.src,dst)
        plan=plan_folder_copy(self.src,self.dst);target=plan.target;target.mkdir();(target/'keep').write_bytes(b'original')
        with self.assertRaises(FileExistsError):execute_folder_copy(plan)
        self.assertEqual(list(target.iterdir()),[target/'keep']);self.assertEqual((target/'keep').read_bytes(),b'original')
    def test_protected_ancestor(self):
        with self.assertRaises(ValueError):plan_folder_copy(self.src,self.dst,protected=(self.src/'sub',))
    def test_replaced_source_or_destination(self):
        for p in (self.src,self.dst):
            plan=plan_folder_copy(self.src,self.dst);old=p.with_name(p.name+'-old');p.rename(old);p.mkdir()
            with self.assertRaises(ValueError):execute_folder_copy(plan)
            self.assertFalse(plan.target.exists());p.rmdir();old.rename(p)
    def test_cancel_before_and_mid_copy(self):
        stop=Event();stop.set();plan=plan_folder_copy(self.src,self.dst)
        with self.assertRaises(ValueError):execute_folder_copy(plan,cancel=stop)
        self.assertFalse(plan.target.exists());stop.clear()
        target,result=execute_folder_copy(plan,cancel=stop,progress=lambda n,total,p:stop.set() if n==1 else None)
        self.assertTrue(result.stopped);self.assertEqual(result.copied,1);self.assertTrue(target.is_dir());self.assertEqual((self.src/'sub'/'file.jpg').read_bytes(),b'photo');self.assertEqual((self.src/'notes.txt').read_bytes(),b'notes')
    def test_links_not_followed(self):
        external=self.root/'external';external.mkdir();(external/'secret').write_bytes(b'private')
        try:(self.src/'linked').symlink_to(external,target_is_directory=True)
        except OSError:self.skipTest('symlink privilege unavailable')
        target,result=execute_folder_copy(plan_folder_copy(self.src,self.dst))
        self.assertTrue(result.errors);self.assertFalse((target/'linked').exists());self.assertEqual((external/'secret').read_bytes(),b'private')

if __name__=='__main__':unittest.main()
