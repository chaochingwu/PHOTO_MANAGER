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
