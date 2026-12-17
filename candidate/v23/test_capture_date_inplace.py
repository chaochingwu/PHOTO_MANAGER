import tempfile, unittest, os
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from capture_date_inplace import plan_dates, apply_dates, apply_date
from jpeg_metadata import without_exif, read_values
from safe_file_engine import SafetyError, compute_sha256
from catalog_db import CatalogDatabase

DATE='2021:06:15 12:34:56'

class CaptureDateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.p=self.root/'照片.jpg'
        ex=Image.Exif();ex[274]=6;ex[271]='Camera'
        Image.new('RGB',(24,32),'blue').save(self.p,exif=ex)
    def test_inplace_no_copy(self):
        before=self.p.read_bytes();rows=plan_dates([self.p],DATE)
        done,err=apply_dates(rows,DATE);self.assertIsNone(err);self.assertTrue(done[0][2]);self.assertEqual(read_values(self.p)[0],DATE)
        self.assertEqual(without_exif(before),without_exif(self.p.read_bytes()));self.assertEqual(list(self.root.iterdir()),[self.p]);self.assertEqual(done[0][1],compute_sha256(self.p))
        with Image.open(self.p) as im:self.assertEqual(im.getexif()[274],6);self.assertEqual(im.getexif()[271],'Camera')
    def test_repeat_noop(self):
        apply_date(plan_dates([self.p],DATE)[0],DATE);before=self.p.read_bytes();self.assertFalse(apply_date(plan_dates([self.p],DATE)[0],DATE)[2]);self.assertEqual(before,self.p.read_bytes())
    def test_stale_batch(self):
        q=self.root/'b.jpg';q.write_bytes(self.p.read_bytes());rows=plan_dates([self.p,q],DATE);before=self.p.read_bytes();q.write_bytes(b'changed')
        with self.assertRaises(SafetyError):apply_dates(rows,DATE)
        self.assertEqual(before,self.p.read_bytes())
    def test_reject_hardlink(self):
        q=self.root/'b.jpg';os.link(self.p,q)
        with self.assertRaises(SafetyError):plan_dates([self.p],DATE)
    def test_invalid_date(self):
        with self.assertRaises(SafetyError):plan_dates([self.p],'2021:02:29 12:00:00')
    def test_failure_retains_original(self):
        before=self.p.read_bytes();rows=plan_dates([self.p],DATE)
        with patch('capture_date_inplace.replace_verified',side_effect=OSError('locked')):done,err=apply_dates(rows,DATE)
        self.assertEqual(done,[]);self.assertIn('復原暫存',err);self.assertEqual(self.p.read_bytes(),before)
    def test_catalog_preserved(self):
        with CatalogDatabase(self.root/'catalog.db') as db:
            db.register_photo(self.p,sha256=compute_sha256(self.p),favorite=True,rating=4,tags=['travel']);old=db.get_photo(self.p)
            p,h,_=apply_date(plan_dates([self.p],DATE)[0],DATE);db.register_photo(p,sha256=h);new=db.get_photo(p)
            for key in ['photo_id','favorite','rating','tags']:self.assertEqual(old[key],new[key])
            self.assertEqual(new['sha256'],h)
    def test_cancel_before_edit(self):
        import threading
        event=threading.Event();event.set();before=self.p.read_bytes();done,err=apply_dates(plan_dates([self.p],DATE),DATE,cancel=event)
        self.assertFalse(done);self.assertIn('取消',err);self.assertEqual(self.p.read_bytes(),before)
