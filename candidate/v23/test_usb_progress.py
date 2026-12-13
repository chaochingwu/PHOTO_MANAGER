import tempfile, threading, unittest, subprocess, sys
from pathlib import Path
from unittest.mock import patch
from iphone_usb import IPhoneUSB, Device, MediaItem, communicate_cancellable
from safe_file_engine import SafetyError, compute_sha256

class ProgressBridge:
    def __init__(self):self.cancel=threading.Event();self.stop_after_copy=False
    def __call__(self,request,timeout=0):
        result=[]
        for n,i in enumerate(request['items'],1):
            (Path(i['target'])/i['name']).write_bytes(b'x'*i['size'])
            Path(request['progress_path']).write_text(str(n),encoding='ascii')
            result.append({'id':i['id'],'size':i['size']})
        if self.stop_after_copy:self.cancel.set()
        return result

class USBProgressTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.stage=self.root/'stage';self.dest=self.root/'dest';self.stage.mkdir();self.dest.mkdir();self.bridge=ProgressBridge();self.usb=IPhoneUSB(self.bridge);self.device=Device('test','iPhone');self.items=[MediaItem(str(i),f'IMG_{i}.HEIC','DCIM',4) for i in range(20)]
    def tearDown(self):self.tmp.cleanup()
    def test_progress_and_marker_cleanup(self):
        events=[];paths,groups,hashes=self.usb.stage(self.device,self.items,self.stage,self.dest,progress=lambda *args:events.append(args))
        self.assertEqual(len(paths),20);self.assertEqual(events[0],('USB 複製',0,20,''));self.assertEqual(events[-1],('暫存驗證',20,20,'IMG_19.HEIC'));self.assertEqual([e[1] for e in events[1:]],list(range(21)));self.assertFalse((self.stage/'.usb-progress').exists());self.assertFalse(list(self.dest.iterdir()))
    def test_cancel_after_copy_isolates_staging(self):
        self.bridge.stop_after_copy=True
        with self.assertRaises(SafetyError):self.usb.stage(self.device,self.items,self.stage,self.dest)
        self.assertFalse(list(self.dest.iterdir()));self.assertTrue((self.stage/'0000000'/'IMG_0.HEIC').is_file())
    def test_cancel_during_hash_prevents_publication(self):
        def cancel_on_hash(path,*,cancel=None):
            self.assertIs(cancel,self.bridge.cancel);cancel.set();return compute_sha256(path,cancel=cancel)
        with patch('iphone_usb.compute_sha256',side_effect=cancel_on_hash):
            with self.assertRaises(SafetyError):self.usb.stage(self.device,self.items,self.stage,self.dest)
        self.assertFalse(list(self.dest.iterdir()))
    def test_casefold_duplicate_ids_fail_before_copy(self):
        with self.assertRaises(SafetyError):self.usb.stage(self.device,[MediaItem('ABC','A.jpg','',3),MediaItem('abc','B.jpg','',3)],self.stage,self.dest)
        self.assertFalse(list(self.stage.iterdir()))
    def test_process_progress_poll(self):
        p=subprocess.Popen([sys.executable,'-c','import sys,time;sys.stdin.buffer.read();time.sleep(.6);print("ok")'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE);polls=[]
        out,err=communicate_cancellable(p,b'',threading.Event(),5,lambda:polls.append(True));self.assertGreaterEqual(len(polls),1);self.assertEqual(out.strip(),b'ok');self.assertEqual(p.returncode,0)

if __name__=='__main__':unittest.main()
