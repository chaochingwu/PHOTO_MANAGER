import json, tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch
from safe_file_engine import SafeFileEngine, SafetyError, compute_sha256
from import_export import ImportExportManager
from takeout import TakeoutWorkspace

class TestTakeoutIntegration(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name); self.dest=self.root/'output'
        self.engine=SafeFileEngine(self.root/'state')
        self.manager=ImportExportManager(self.dest,self.engine)
    def archive(self,name,entries):
        p=self.root/name
        with zipfile.ZipFile(p,'w') as z:
            for n,b in entries.items():z.writestr(n,b)
        return p
    def test_multizip_date_gps_and_original_bytes(self):
        p=self.archive('a.zip',{'Takeout/Photos/2020/IMG.heic':b'heic','Takeout/Photos/2020/IMG.mov':b'mov'})
        meta=json.dumps({'photoTakenTime':{'timestamp':'1577836800'},'geoDataExif':{'latitude':24.8,'longitude':121.0}})
        q=self.archive('b.zip',{'Takeout/Photos/2020/IMG.heic.supplemental-metadata.json':meta})
        before=[compute_sha256(x) for x in (p,q)]
        r=self.manager.import_takeout([p,q]); self.assertEqual(len(r),2)
        self.assertEqual(Path(r[0]['dest']).relative_to(self.dest).as_posix(),'2020/2020-01-01/2020-01-01_001.heic')
        self.assertEqual(Path(r[0]['dest']).stem,Path(r[1]['dest']).stem)
        self.assertEqual(r[0]['takeout_gps'],(24.8,121.0)); self.assertEqual(Path(r[0]['dest']).read_bytes(),b'heic')
        self.assertEqual(before,[compute_sha256(x) for x in (p,q)])
    def test_zip_escape(self):
        p=self.archive('bad.zip',{'../bad.jpg':b'x'})
        with self.assertRaises(SafetyError): self.manager.import_takeout([p])
        self.assertFalse(self.dest.exists())
    def test_windows_zip_escape(self):
        p=self.archive('bad.zip',{'..\\bad.jpg':b'x'})
        with self.assertRaises(SafetyError): self.manager.import_takeout([p])
    def test_ambiguous_json(self):
        a=self.archive('a.zip',{'Photos/p.jpg':b'photo','Photos/p.jpg.json':'{}'})
        b=self.archive('b.zip',{'Photos/p.jpg.supplemental-metadata.json':'{}'})
        with TakeoutWorkspace([a,b]) as w:
            self.assertIsNone(w.items[0].sidecar); self.assertEqual(w.items[0].warning,'Ambiguous JSON')
    def test_unknown_and_custom_folders(self):
        p=self.root/'a.mov'; p.write_bytes(b'a');r=self.manager.import_files([p]);self.assertEqual(Path(r[0]['dest']).parent.name,'Unknown_Date')
        r=self.manager.import_files([p],naming_callback=lambda *args:'旅行/日本/影片.mov');self.assertTrue((self.dest/'旅行/日本/影片.mov').is_file())
    def test_post_preview_source_change_aborts_all(self):
        p=self.root/'a.mov';q=self.root/'b.mov';p.write_bytes(b'a');q.write_bytes(b'b');plan=self.manager.preview_import([p,q]);q.write_bytes(b'c')
        with self.assertRaises(SafetyError):self.manager.execute_import(plan)
        self.assertFalse(self.dest.exists())
    def test_post_preview_destination_conflict(self):
        p=self.root/'a.mov';p.write_bytes(b'a');plan=self.manager.preview_import([p]);dest=plan[0].dest;dest.parent.mkdir(parents=True);dest.write_bytes(b'keep')
        with self.assertRaises(SafetyError):self.manager.execute_import(plan)
        self.assertEqual(dest.read_bytes(),b'keep')
    def test_custom_path_escape(self):
        p=self.root/'a.mov';p.write_bytes(b'a')
        for name in ('../bad.mov','C:/bad.mov','a/CON.mov'):
            with self.assertRaises(SafetyError):self.manager.preview_import([p],naming_callback=lambda *args:name)
    def test_capacity(self):
        p=self.root/'a.mov';p.write_bytes(b'a')
        with patch('import_export.shutil.disk_usage',return_value=type('Disk',(),{'free':0})()):
            with self.assertRaises(SafetyError):self.manager.preview_import([p])
        self.assertFalse(self.dest.exists())
    def test_same_stem_different_folders(self):
        a=self.root/'a';b=self.root/'b';a.mkdir();b.mkdir();p=a/'x.heic';q=b/'x.mov';p.write_bytes(b'a');q.write_bytes(b'b');r=self.manager.preview_import([p,q]);self.assertNotEqual(r[0].dest.stem,r[1].dest.stem)
    def test_single_file_metadata_read_once(self):
        p=self.root/'single.jpg';p.write_bytes(b'abc')
        with patch('import_export.read_exif_date',return_value='2024:02:29 12:00:00') as read:
            plan=self.manager.preview_import([p]);self.assertEqual(read.call_count,1)
        self.assertEqual(plan[0].captured,'2024:02:29 12:00:00')
