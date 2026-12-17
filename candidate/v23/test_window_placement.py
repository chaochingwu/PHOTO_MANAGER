import unittest
from window_placement import nearest_screen, fit_window, drag_window

class WindowPlacementTests(unittest.TestCase):
    def test_negative_monitor(self):
        a=(-1920,0,1920,1040)
        self.assertEqual(fit_window(a,(1400,850)),(-1660,95,1400,850))
    def test_scaled_monitor(self):
        self.assertEqual(fit_window((0,0,1280,680),(1400,850)),(0,0,1280,680))
    def test_vertical_monitor(self):
        self.assertEqual(fit_window((0,-1600,900,1600),(1400,850)),(0,-1225,900,850))
    def test_gap_not_virtual_desktop(self):
        areas=[(0,0,1280,680),(1920,0,1920,1040)]
        self.assertEqual(nearest_screen((1400,300),areas),0)
        self.assertEqual(nearest_screen((1800,300),areas),1)
    def test_point_inside_left(self):
        self.assertEqual(nearest_screen((-1,400),[(-1920,0,1920,1040),(0,0,1280,680)]),0)
    def test_oversize_minimum(self):
        self.assertEqual(fit_window((300,40,640,400),(1400,850),(700,450)),(300,40,700,450))
    def test_drag_anchor(self):
        self.assertEqual(drag_window((-1920,0,1920,1040),(-1000,100),(1000,800),(.25,12)),(-1250,88,1000,800))
    def test_drag_clamp_at_screen_edges(self):
        self.assertEqual(drag_window((1920,0,1280,680),(3180,650),(1000,600),(.25,12)),(2200,80,1000,600))
    def test_invalid_screen(self):
        with self.assertRaises(ValueError):fit_window((0,0,0,0),(100,100))
        with self.assertRaises(ValueError):nearest_screen((0,0),[])
