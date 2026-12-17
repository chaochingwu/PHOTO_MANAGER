import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
import screen_capture as cap

class CaptureSafety(unittest.TestCase):
    def test_no_display_is_failure_not_fake_screenshot(self):
        with tempfile.TemporaryDirectory() as d, patch.object(cap,'HAS_PYSIDE6',False):
            svc=cap.ScreenCaptureService(Path(d))
            self.assertEqual(svc.list_screens_info(),[])
            with self.assertRaises(RuntimeError):svc.capture_fullscreen()
            self.assertFalse(svc.copy_to_clipboard(Image.new('RGB',(1,1))))
            self.assertIsNone(svc.last_capture)

    def test_explicit_test_grabber_receives_screen_index(self):
        with tempfile.TemporaryDirectory() as d:
            seen=[]
            def grab(index):seen.append(index);return Image.new('RGBA',(200,100)),2.0
            svc=cap.ScreenCaptureService(Path(d),grabber=grab)
            img,res=svc.capture_fullscreen(2)
            self.assertEqual(seen,[2]);self.assertEqual(res.screen_index,2);self.assertEqual(img.size,(200,100))
            self.assertEqual(res.dpi_scale,2.0)

    def test_region_repeat_uses_selected_screen_and_detected_dpr(self):
        with tempfile.TemporaryDirectory() as d:
            seen=[]
            def grab(index):
                seen.append(index)
                return Image.new('RGBA',(200,100)),2.0
            svc=cap.ScreenCaptureService(Path(d),grabber=grab)
            image,result=svc.capture_region((10,5,20,10),screen_index=1)
            self.assertEqual(image.size,(40,20))
            svc.capture_fullscreen(0)
            repeated,result=svc.repeat_last_region()
            self.assertEqual(seen,[1,0,1])
            self.assertEqual(repeated.size,(40,20))
            self.assertEqual(result.dpi_scale,2.0)

    def test_outside_region_is_not_published(self):
        with tempfile.TemporaryDirectory() as d:
            svc=cap.ScreenCaptureService(Path(d),grabber=lambda i:(Image.new('RGBA',(100,100)),1.0))
            for rect in ((100,0,5,5),(-1,0,5,5),(98,98,5,5)):
                with self.subTest(rect=rect),self.assertRaises(ValueError):
                    svc.capture_region(rect)
            self.assertIsNone(svc.last_region_logical)
            self.assertIsNone(svc.last_capture)

    def test_save_existing_destination_never_overwrites(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); svc=cap.ScreenCaptureService(root)
            out=root/'existing.png'; out.write_bytes(b'original')
            with self.assertRaises(FileExistsError):
                svc.save_image(Image.new('RGB',(4,4)),out)
            self.assertEqual(out.read_bytes(),b'original')
            self.assertEqual(list(root.iterdir()),[out])

    def test_save_collision_during_encoding_preserves_other_file(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); svc=cap.ScreenCaptureService(root)
            out=root/'race.png'; original_save=Image.Image.save
            def racing_save(img, fp, *args, **kwargs):
                original_save(img,fp,*args,**kwargs)
                out.write_bytes(b'external')
            with patch.object(Image.Image,'save',racing_save):
                with self.assertRaises(FileExistsError):
                    svc.save_image(Image.new('RGB',(4,4)),out)
            self.assertEqual(out.read_bytes(),b'external')
            self.assertEqual(list(root.iterdir()),[out])

    def test_encoding_failure_leaves_no_published_file(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); svc=cap.ScreenCaptureService(root)
            out=root/'failed.png'
            def failing_save(img,fp,*args,**kwargs):
                fp.write(b'partial')
                raise OSError('injected encoding error')
            with patch.object(Image.Image,'save',failing_save):
                with self.assertRaises(OSError):
                    svc.save_image(Image.new('RGB',(4,4)),out)
            self.assertFalse(out.exists())
            self.assertEqual(list(root.iterdir()),[])

    def test_save_valid_png_and_jpeg(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); svc=cap.ScreenCaptureService(root)
            for name,fmt,expected in [('ok.png','PNG','PNG'),('ok.jpg','JPG','JPEG')]:
                out=root/name
                self.assertEqual(svc.save_image(Image.new('RGBA',(8,6)),out,fmt),out)
                with Image.open(out) as img:
                    self.assertEqual((img.format,img.size),(expected,(8,6)))
                    img.verify()
            self.assertEqual(sorted(p.name for p in root.iterdir()),['ok.jpg','ok.png'])
