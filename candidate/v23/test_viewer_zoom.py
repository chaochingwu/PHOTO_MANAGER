import unittest
from viewer_zoom import zoom_geometry
class ZoomTests(unittest.TestCase):
    def test_center(self):self.assertEqual(zoom_geometry(800,600,1600,1200,0,0,400,300,800,600),(400,300))
    def test_offset(self):self.assertEqual(zoom_geometry(1600,1200,3200,2400,100,200,100,100,800,600),(300,500))
    def test_fit(self):self.assertEqual(zoom_geometry(1600,1200,400,300,200,200,400,300,800,600),(0,0))
    def test_edges(self):self.assertEqual(zoom_geometry(400,300,800,600,0,0,0,0,800,600),(0,0))
