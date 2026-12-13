import unittest, tempfile
from pathlib import Path
from unittest.mock import patch
from iphone_usb import IPhoneUSB, MediaItem, paired_selection, ShellBridge
from import_export import ImportExportManager
from safe_file_engine import SafeFileEngine, SafetyError, compute_sha256

class FakeBridge:
    def __init__(self, mode='ok'):
        self.mode=mode;self.calls=[]
    def __call__(self,r,timeout=180):
        self.calls.append(r)
        if r['op']=='devices':return [{'id':'dev-1','name':'Apple iPhone'}]
        if r['op']=='scan':return [{'id':'1','name':'IMG_001.HEIC','group':'DCIM/100APPLE','size':4},{'id':'2','name':'IMG_001.MOV','group':'DCIM/100APPLE','size':5},{'id':'3','name':'IMG_001.HEIC','group':'DCIM/101APPLE','size':6}]
        result=[]
        for i in r['items']:
            if self.mode=='disconnect':raise SafetyError('Disconnected')
            p=Path(i['target'])/i['name'];p.write_bytes(b'a'*(i['size']-1 if self.mode=='truncated' else i['size']))
            if self.mode=='extra':(p.parent/'unexpected.txt').write_text('bad')
            result.append({'id':i['id'],'size':i['size']})
        return result[:-1] if self.mode=='partial' else result

class USBTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.stage=self.root/'stage';self.dest=self.root/'dest';self.stage.mkdir();self.dest.mkdir();self.b=FakeBridge();self.usb=IPhoneUSB(self.b);self.d=self.usb.devices()[0];self.items=self.usb.scan(self.d)
    def tearDown(self):self.tmp.cleanup()
    def test_scan(self):self.assertEqual(len(self.items),3);self.assertEqual(self.d.name,'Apple iPhone')
    def test_pair_only_same_group(self):self.assertEqual({i.id for i in paired_selection(self.items,[self.items[0]])},{'1','2'})
    def test_staging_and_publish(self):
        paths,groups,hashes=self.usb.stage(self.d,self.items,self.stage,self.dest)
        self.assertEqual(len(paths),3);self.assertEqual(len(set(paths)),3)
        m=ImportExportManager(self.dest,SafeFileEngine(self.root/'ops'),lambda p,i,date:f'2024/2024-01-01/2024-01-01_{i+1:03d}{p.suffix.lower()}')
        plan=m.preview_import(paths,source_groups=groups);self.assertEqual(plan[0].dest.stem,plan[1].dest.stem)
        results=m.execute_import(plan);self.assertEqual(len(results),3)
        for a in plan:self.assertEqual(compute_sha256(a.dest),hashes[a.source]);self.assertTrue(a.source.exists())
    def test_truncated(self):self.b.mode='truncated';self.assertRaises(SafetyError,self.usb.stage,self.d,self.items,self.stage,self.dest);self.assertFalse(list(self.dest.iterdir()))
    def test_partial_response(self):self.b.mode='partial';self.assertRaises(SafetyError,self.usb.stage,self.d,self.items,self.stage,self.dest);self.assertFalse(list(self.dest.iterdir()))
    def test_disconnect(self):self.b.mode='disconnect';self.assertRaises(SafetyError,self.usb.stage,self.d,self.items,self.stage,self.dest);self.assertFalse(list(self.dest.iterdir()))
    def test_unexpected_file(self):self.b.mode='extra';self.assertRaises(SafetyError,self.usb.stage,self.d,self.items,self.stage,self.dest)
    def test_unknown_size(self):self.assertRaises(SafetyError,self.usb.stage,self.d,[MediaItem('x','p.jpg','',0)],self.stage,self.dest)
    def test_capacity(self):
        with patch('iphone_usb.shutil.disk_usage',return_value=type('D',(),{'free':1})()):self.assertRaises(SafetyError,self.usb.stage,self.d,self.items,self.stage,self.dest)
        self.assertFalse(list(self.stage.iterdir()))
    def test_unsafe_name(self):
        self.assertRaises(SafetyError,self.usb.stage,self.d,[MediaItem('x','../p.jpg','',4)],self.stage,self.dest)
    def test_overlap(self):self.assertRaises(SafetyError,self.usb.stage,self.d,self.items,self.stage,self.root)
    def test_duplicate_id(self):self.assertRaises(SafetyError,self.usb.stage,self.d,[self.items[0],self.items[0]],self.stage,self.dest)
    def test_preview_callable_not_shadowed(self):
        import ast
        tree=ast.parse((Path(__file__).parent/'main.py').read_text(encoding='utf-8')); cls=next(c for c in tree.body if isinstance(c,ast.ClassDef) and c.name=='Browser');methods={n.name for n in cls.body if isinstance(n,ast.FunctionDef)}
        assigned={n.attr for n in ast.walk(cls) if isinstance(n,ast.Attribute) and isinstance(n.ctx,ast.Store) and isinstance(n.value,ast.Name) and n.value.id=='self'}
        self.assertFalse(methods & assigned,methods & assigned)
    def test_non_windows_guard(self):
        import os
        if os.name!='nt':self.assertRaises(SafetyError,ShellBridge(),{'op':'devices'})

    @unittest.skipUnless(__import__('os').name=='nt','Windows PowerShell parser only')
    def test_windows_powershell_syntax(self):
        import os, subprocess, base64
        from iphone_usb import _PS
        ps=Path(os.environ['SystemRoot'])/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'
        # Parse the exact embedded script without executing COM or touching a device.
        payload=base64.b64encode(_PS.encode('utf-16-le')).decode('ascii')
        # Read stdin as data. PowerShell 5.1 can split long -Command - lines.
        script = ("$ErrorActionPreference='Stop'; $data=[Console]::In.ReadToEnd(); "
                  f"if ($data.Length -ne {len(payload)}) {{ exit 2 }}; "
                  "$null=[ScriptBlock]::Create([Text.Encoding]::Unicode.GetString("
                  "[Convert]::FromBase64String($data))); exit 0")
        r=subprocess.run([str(ps),'-NoProfile','-NonInteractive','-Command',script],input=payload.encode('ascii'),capture_output=True,timeout=30)
        self.assertEqual(r.returncode,0,r.stderr.decode(errors='replace'))

if __name__=='__main__':unittest.main()
