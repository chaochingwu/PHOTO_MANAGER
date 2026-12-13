import unittest
from PIL import Image
from screen_capture import ScrollFrames
from window_capture import capture_handle
from test_window_capture import MockApi


def document(n=220,w=12):
    im=Image.new('RGBA',(w,n));im.putdata([(y%256,x,(y//256)%256,255) for y in range(n) for x in range(w)])
    return im


class ScrollCaptureTests(unittest.TestCase):
    def test_variable_verified_overlap(self):
        im=document();s=ScrollFrames();w=im.width
        for y in (0,35,80,120):self.assertTrue(s.append(im.crop((0,y,w,y+80))))
        self.assertEqual(s.image().tobytes(),im.crop((0,0,w,200)).tobytes())
        self.assertFalse(s.append(im.crop((0,120,w,200))))
        self.assertEqual(s.count,4)
    def test_no_overlap_or_changed_dimensions(self):
        im=document();s=ScrollFrames();s.append(im.crop((0,0,12,80)))
        for frame in (im.crop((0,100,12,180)),im.crop((0,20,11,100))):
            with self.assertRaises(RuntimeError):s.append(frame)
        self.assertEqual(s.count,1)
    def test_ambiguous_overlap_is_rejected(self):
        a=Image.new('RGBA',(12,80));b=a.copy()
        a.paste((255,0,0,255),(0,0,12,1));b.paste((0,255,0,255),(0,79,12,80))
        s=ScrollFrames();s.append(a)
        with self.assertRaisesRegex(RuntimeError,'唯一'):s.append(b)
    def test_limits_preserve_prior_frames(self):
        im=document();s=ScrollFrames(max_pixels=12*90);s.append(im.crop((0,0,12,80)))
        with self.assertRaisesRegex(RuntimeError,'像素'):s.append(im.crop((0,20,12,100)))
        self.assertEqual(s.height,80)
        s=ScrollFrames(max_frames=1);s.append(im.crop((0,0,12,80)))
        with self.assertRaisesRegex(RuntimeError,'上限'):s.append(im.crop((0,20,12,100)))
    def test_child_requires_parent_and_process(self):
        api=MockApi();api.IsChild=lambda parent,child:parent==42 and child==43
        self.assertEqual(capture_handle((42,123,'parent'),(43,123,'control'),api=api),43)
        with self.assertRaises(RuntimeError):capture_handle((42,123,'parent'),(44,123,'wrong'),api=api)
        with self.assertRaises(RuntimeError):capture_handle((42,123,'parent'),(43,999,'wrong'),api=api)
        api.front=100
        with self.assertRaises(RuntimeError):capture_handle((42,123,'parent'),(43,123,'control'),api=api)
