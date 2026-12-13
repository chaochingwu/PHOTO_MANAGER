import unittest, subprocess, threading, sys, time
from iphone_usb import communicate_cancellable
from safe_file_engine import SafetyError
class USBProcessTests(unittest.TestCase):
    def child(self,code):return subprocess.Popen([sys.executable,'-c',code],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    def test_cancel_reaps_child(self):
        p=self.child('import time;time.sleep(60)');cancel=threading.Event();timer=threading.Timer(.3,cancel.set);timer.start()
        try:
            start=time.monotonic()
            with self.assertRaises(SafetyError):communicate_cancellable(p,b'',cancel,30)
            self.assertLess(time.monotonic()-start,5);self.assertIsNotNone(p.poll())
        finally:timer.cancel()
    def test_timeout_reaps_child(self):
        p=self.child('import time;time.sleep(60)')
        with self.assertRaises(SafetyError):communicate_cancellable(p,b'',threading.Event(),.3)
        self.assertIsNotNone(p.poll())
    def test_success_after_poll(self):
        p=self.child('import sys,time; s=sys.stdin.buffer.read();time.sleep(.35);sys.stdout.buffer.write(s)')
        out,err=communicate_cancellable(p,b'hello',threading.Event(),5);self.assertEqual(out,b'hello');self.assertEqual(p.returncode,0)
