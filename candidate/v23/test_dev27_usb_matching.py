import hashlib,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
from import_export import ImportAction,find_existing_imports,verify_existing_imports
from safe_file_engine import compute_sha256,SafetyError
from iphone_usb import IPhoneUSB,Device

class USBMatchingTests(unittest.TestCase):
    def test_5000_equal_size_candidates_exact_index_and_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();dst=root/'dest';dst.mkdir()
            stage=root/'stage';stage.mkdir()
            plan=[];expected={}
            def digest(data):return hashlib.sha256(data).hexdigest()
            for i in range(5000):
                data=i.to_bytes(8,'big')
                p=dst/f'old_{i:05d}.jpg';p.write_bytes(data)
                src=stage/f'new_{i:05d}.jpg'
                plan.append(ImportAction(src,dst/f'new_{i:05d}.jpg',digest(data),8,None))
                expected[src]=p
            for i in range(100):
                src=stage/f'missing_{i}.jpg'
                plan.append(ImportAction(src,dst/src.name,digest((i+6000).to_bytes(8,'big')),8,None))
            cancel=threading.Event();start=time.perf_counter()
            with patch('import_export.compute_sha256',wraps=compute_sha256) as hashed:
                actual=find_existing_imports(tuple(reversed(plan)),dst,cancel=cancel)
                self.assertEqual(actual,expected)
                self.assertEqual(hashed.call_count,5000)
                self.assertTrue(all(c.kwargs.get('cancel') is cancel for c in hashed.call_args_list))
            verify_existing_imports(plan,actual,dst,cancel)
            print('DEV27 USB retry 5000 equal-size candidates / 5100 actions verified',round(time.perf_counter()-start,3),'seconds',flush=True)
            def stop_hash(path,*,cancel=None):
                cancel.set();return compute_sha256(path,cancel=cancel)
            with patch('import_export.compute_sha256',side_effect=stop_hash):
                with self.assertRaises(SafetyError):find_existing_imports(plan,dst,cancel=cancel)
            self.assertEqual(len(list(dst.iterdir())),5000)

    def test_device_scan_uses_large_cancellable_timeout(self):
        calls=[]
        def bridge(request,timeout=0):
            calls.append((request,timeout))
            return [{'id':'a','name':'IMG_001.HEIC','group':'DCIM','size':10}]
        rows=IPhoneUSB(bridge).scan(Device('phone','iPhone'))
        self.assertEqual(len(rows),1)
        self.assertEqual(calls,[({'op':'scan','device':'phone'},900)])
