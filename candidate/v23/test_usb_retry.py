import tempfile, threading, unittest
from pathlib import Path
from unittest.mock import patch
from import_export import ImportExportManager, find_existing_imports, verify_existing_imports
from safe_file_engine import SafeFileEngine, SafetyError, compute_sha256

class USBRetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.stage=self.root/'stage';self.dest=self.root/'dest';self.stage.mkdir();self.dest.mkdir()
        self.manager=ImportExportManager(self.dest,SafeFileEngine(self.root/'ops'),lambda p,i,d: f'Family/{i+1:03d}{p.suffix}')
    def tearDown(self):self.tmp.cleanup()
    def media(self,name,content,folder='stage'):
        p=self.root/folder/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(content);return p
    def test_retry_matches_renamed_content(self):
        a=self.media('IMG_1.jpg',b'photo');b=self.media('renamed.jpg',b'photo','dest/archive');plan=self.manager.preview_import([a]);self.assertEqual(find_existing_imports(plan,self.dest),{a:b});verify_existing_imports(plan,{a:b},self.dest)
    def test_same_size_different_content_not_skipped(self):
        a=self.media('IMG_1.jpg',b'aaaa');self.media('same.jpg',b'bbbb','dest');plan=self.manager.preview_import([a]);self.assertEqual(find_existing_imports(plan,self.dest),{})
    def test_hash_only_matching_size_and_extension(self):
        a=self.media('IMG_1.jpg',b'1234');b=self.media('same.jpg',b'1234','dest');self.media('large.jpg',b'12345','dest');self.media('other.mov',b'1234','dest');plan=self.manager.preview_import([a]);
        with patch('import_export.compute_sha256',wraps=compute_sha256) as digest:
            self.assertEqual(find_existing_imports(plan,self.dest),{a:b});self.assertEqual([call.args[0] for call in digest.call_args_list],[b])
    def test_live_pair_skip_only_when_complete_and_together(self):
        a=self.media('IMG_1.HEIC',b'image');b=self.media('IMG_1.MOV',b'movie');p=self.media('old.HEIC',b'image','dest');self.media('other.MOV',b'movie','dest');plan=self.manager.preview_import([a,b]);self.assertEqual(find_existing_imports(plan,self.dest),{});q=self.media('old.MOV',b'movie','dest');self.assertEqual(find_existing_imports(plan,self.dest),{a:p,b:q})
    def test_deleted_or_changed_match_fails_closed(self):
        a=self.media('IMG_1.jpg',b'aaaa');b=self.media('same.jpg',b'aaaa','dest');plan=self.manager.preview_import([a]);hits=find_existing_imports(plan,self.dest);b.write_bytes(b'bbbb');self.assertRaises(SafetyError,verify_existing_imports,plan,hits,self.dest)
    def test_cancel_at_group_boundary_and_retry(self):
        a=self.media('IMG_1.HEIC',b'image');b=self.media('IMG_1.MOV',b'movie');c=self.media('IMG_2.JPG',b'other');plan=self.manager.preview_import([a,b,c]);cancel=threading.Event();events=[]
        def report(*row):
            if row[0]=="安全匯入":events.append(row);cancel.set()
        with self.assertRaises(SafetyError):self.manager.execute_import(plan,cancel=cancel,progress=report)
        self.assertEqual(len(events),2);self.assertTrue(plan[0].dest.exists());self.assertTrue(plan[1].dest.exists());self.assertFalse(plan[2].dest.exists());self.assertTrue(all(x.exists() for x in (a,b,c)))
        retry=self.manager.preview_import([a,b,c]);hits=find_existing_imports(retry,self.dest);self.assertEqual(set(hits),{a,b});self.assertEqual(len(self.manager.execute_import([x for x in retry if x.source not in hits])),1)
    def test_cancel_before_scan(self):
        a=self.media('IMG_1.jpg',b'aaaa');plan=self.manager.preview_import([a]);cancel=threading.Event();cancel.set();self.assertRaises(SafetyError,lambda:find_existing_imports(plan,self.dest,cancel=cancel))
