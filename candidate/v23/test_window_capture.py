import unittest
from window_capture import validate_window
class MockApi:
    def __init__(self):self.valid=True;self.visible=True;self.minimized=False;self.pid=123;self.front=42
    def IsWindow(self,h):return self.valid
    def IsWindowVisible(self,h):return self.visible
    def IsIconic(self,h):return self.minimized
    def GetWindowThreadProcessId(self,h,p):p._obj.value=self.pid
    def GetForegroundWindow(self):return self.front
class WindowCaptureTests(unittest.TestCase):
    def test_valid_window(self):self.assertEqual(validate_window((42,123,'Target'),foreground=True,api=MockApi()),42)
    def test_invalid_window_stops(self):
        for key,value in [('valid',False),('visible',False),('minimized',True),('pid',124),('front',43)]:
            api=MockApi();setattr(api,key,value)
            with self.subTest(key=key),self.assertRaises(RuntimeError):validate_window((42,123,'Target'),foreground=True,api=api)
