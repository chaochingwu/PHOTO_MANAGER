import tempfile,unittest
from pathlib import Path
from iphone_usb import IPhoneUSB,Device,MediaItem
from safe_file_engine import SafetyError

class USBIdentityTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.stage=self.root/'stage';self.dest=self.root/'dest'
        self.stage.mkdir();self.dest.mkdir()
        self.items=[MediaItem('1','IMG_01.jpg','DCIM',4)]
        self.device=Device('phone','iPhone')
    def test_late_unsafe_name_creates_no_staging_entries(self):
        items=self.items+[MediaItem('2','../bad.jpg','DCIM',4)]
        calls=[]
        with self.assertRaises((SafetyError,ValueError)):
            IPhoneUSB(lambda *a,**k:calls.append(a)).stage(self.device,items,self.stage,self.dest)
        self.assertFalse(calls);self.assertFalse(list(self.stage.iterdir()))
    def test_destination_replaced_during_transfer_fails_closed(self):
        def bridge(r,timeout=0):
            for item in r['items']:(Path(item['target'])/item['name']).write_bytes(b'data')
            self.dest.rename(self.root/'old-dest');self.dest.mkdir()
            return [{'id':'1','size':4}]
        with self.assertRaises(SafetyError):
            IPhoneUSB(bridge).stage(self.device,self.items,self.stage,self.dest)
        self.assertFalse(list(self.dest.iterdir()))
        self.assertEqual((self.stage/'0000000'/'IMG_01.jpg').read_bytes(),b'data')
    def test_stage_replaced_during_transfer_never_unlinks_new_marker(self):
        def bridge(r,timeout=0):
            for item in r['items']:(Path(item['target'])/item['name']).write_bytes(b'data')
            self.stage.rename(self.root/'old-stage');self.stage.mkdir()
            (self.stage/'.usb-progress').write_text('replacement',encoding='utf-8')
            return [{'id':'1','size':4}]
        with self.assertRaises(SafetyError):
            IPhoneUSB(bridge).stage(self.device,self.items,self.stage,self.dest)
        self.assertEqual((self.stage/'.usb-progress').read_text(encoding='utf-8'),'replacement')
        self.assertTrue((self.root/'old-stage'/'0000000'/'IMG_01.jpg').exists())
        self.assertFalse(list(self.dest.iterdir()))
