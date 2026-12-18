import unittest,tempfile
from pathlib import Path
from PIL import Image
from naming_profiles import archive_namer, validate_profile, NamingProfiles, profile_namer
from screenshot_archive import screenshot_reason, screenshot_date
from import_export import ImportExportManager
from organize import RecoverableOrganizer, preview_organize
from safe_file_engine import SafeFileEngine

class ScreenshotArchiveTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name);self.src=self.root/'src';self.src.mkdir()
        self.dst=self.root/'dst';self.dst.mkdir()
        self.engine=SafeFileEngine(self.root/'state')
        self.normal=self.src/'IMG_100.png'
        self.first=self.src/'Screenshot_2026-12-18.PNG'
        self.second=self.src/'截圖_20261219.png'
        self.unknown=self.src/'Screen Shot.png'
        for p in (self.normal,self.first,self.second,self.unknown):
            Image.new('RGB',(20,20),'red').save(p)
        self.sources=(self.normal,self.first,self.second,self.unknown)
        self.options={'template':'%D_%N','layout':1,'screenshot_folder_enabled':True,'screenshot_name_mode':1}
    def names(self,p=None):
        return archive_namer(self.options if p is None else p,self.sources)
    def test_classification_not_png_or_no_exif(self):
        self.assertFalse(screenshot_reason(self.normal))
        self.assertFalse(screenshot_reason(self.src/'screenshots_report.png'))
        self.assertFalse(screenshot_reason(self.src/'Screenshots'/'file.mov'))
        self.assertTrue(screenshot_reason(self.src/'Screenshots'/'IMG_1.jpg'))
        self.assertTrue(screenshot_reason(self.src/'螢幕截圖 2026-12-18.png'))
        self.assertTrue(screenshot_reason(self.src/'capture_20261218_131415_123456.png'))
        self.assertFalse(screenshot_reason(self.src/'capture_20261218.png'))
        self.assertEqual(screenshot_date(self.src/'capture_20261218_131415_123456.png',None),'2026-12-18')
    def test_full_date_and_sequence(self):
        n=self.names()
        self.assertEqual(Path(n(self.first,1,None)),Path('SCREENSHOTS/截圖_2026-12-18_001.PNG'))
        self.assertEqual(Path(n(self.second,2,None)),Path('SCREENSHOTS/截圖_2026-12-19_002.png'))
        self.assertEqual(Path(n(self.unknown,3,None)),Path('SCREENSHOTS/截圖_Unknown_Date_003.png'))
        self.assertEqual(n(self.normal,0,None),'Unknown_Date_001.png')
        self.assertEqual(n(self.first,1,None),n(self.first,1,None))
    def test_year_and_hierarchy(self):
        n=self.names({**self.options,'screenshot_name_mode':2,'layout':3,'screenshot_folder':'截圖','digits':4,'start':7})
        self.assertEqual(Path(n(self.first,1,None)),Path('截圖/2026/12/截圖_2026_0007.PNG'))
        self.assertEqual(Path(n(self.unknown,3,None)),Path('截圖/Unknown_Date/Unknown_Date/截圖_Unknown_Date_0009.png'))
    def test_route_and_rename_independent(self):
        n=self.names({**self.options,'screenshot_folder_enabled':False})
        self.assertEqual(n(self.first,1,None),'截圖_2026-12-18_001.PNG')
        n=self.names({**self.options,'screenshot_name_mode':3})
        self.assertEqual(Path(n(self.first,1,None)),Path('SCREENSHOTS/'+self.first.name))
        n=self.names({**self.options,'screenshot_name_mode':0})
        self.assertEqual(Path(n(self.first,1,None)),Path('SCREENSHOTS/2026-12-18_002.PNG'))
    def test_disabled_preserves_normal_and_missing_date_continues(self):
        n=self.names({'layout':1,'template':'%D_%N'})
        self.assertFalse(n.classification(self.first))
        self.assertEqual(n(self.first,1,None),'Unknown_Date_002.PNG')
        self.assertEqual(n(self.first,1,'2025:01:02'),'2025-01-02_002.PNG')
        with self.assertRaises(ValueError):profile_namer({'template':'%D_%N'})(self.first,0,None)
    def test_dates_and_manual_override(self):
        self.assertEqual(screenshot_date(self.first,'2025:01:01'),'2026-12-18')
        self.assertEqual(screenshot_date(self.unknown,'2025:01:01'),'2025-01-01')
        self.assertEqual(screenshot_date(self.src/'Screenshot_2026-02-30.png',None),'Unknown_Date')
        self.assertEqual(screenshot_date(self.first,None,'2024-06-01'),'2024-06-01')
        n=archive_namer(self.options,self.sources,{self.normal:True,self.first:False})
        self.assertEqual(n.classification(self.normal),'手動指定截圖')
        self.assertFalse(n.classification(self.first))
        self.assertEqual(Path(n(self.second,2,None)),Path('SCREENSHOTS/截圖_2026-12-19_002.png'))
    def test_invalid_folder_and_types(self):
        for f in ('../escape','A/B','CON','.PHOTO_MANAGER_RECOVERY','C:/outside',''):
            with self.subTest(folder=f),self.assertRaises(Exception):validate_profile({**self.options,'screenshot_folder':f})
        with self.assertRaises(ValueError):validate_profile({**self.options,'screenshot_name_mode':True})
    def test_profile_roundtrip(self):
        store=NamingProfiles(self.root/'profiles.json');store.save('screens',self.options)
        self.assertEqual(store.load()['screens'],validate_profile(self.options))
        store.save('old',{})
        self.assertFalse(store.load()['old']['screenshot_folder_enabled'])
    def test_copy_conflict_and_bytes(self):
        n=self.names();manager=ImportExportManager(self.dst,self.engine,n)
        first=manager.preview_import(self.sources)
        collision=first[1].dest;collision.parent.mkdir();collision.write_bytes(b'keep')
        plan=manager.preview_import(self.sources)
        self.assertNotEqual(plan[1].dest,collision)
        before={p:p.read_bytes() for p in self.sources}
        self.assertEqual(len(manager.execute_import(plan)),4)
        self.assertEqual(collision.read_bytes(),b'keep')
        for a in plan:self.assertEqual(a.dest.read_bytes(),before[a.source]);self.assertEqual(a.source.read_bytes(),before[a.source])
    def test_move_undo_and_bytes(self):
        n=self.names();m=RecoverableOrganizer(self.engine)
        before={p:p.read_bytes() for p in self.sources}
        plan=preview_organize(self.sources,self.dst,n,native=True,number_conflicts=True)
        self.assertEqual(len(plan),4)
        log,records=m.execute(plan);self.assertEqual(len(records),4)
        for a in plan:self.assertFalse(a.source.exists());self.assertEqual(a.dest.read_bytes(),before[a.source])
        self.assertEqual(len(m.undo(log)),4)
        for a in plan:self.assertEqual(a.source.read_bytes(),before[a.source]);self.assertFalse(a.dest.exists())
    def test_live_photo_unchanged(self):
        a=self.src/'Screenshot_20261218.heic';b=a.with_suffix('.mov')
        a.write_bytes(b'heic');b.write_bytes(b'mov')
        n=archive_namer(self.options,[a,b],{a:True})
        self.assertFalse(n.classification(a))
        plan=ImportExportManager(self.dst,self.engine,n).preview_import([a,b])
        self.assertEqual(plan[0].dest.stem,plan[1].dest.stem)
        self.assertFalse(any('SCREENSHOTS' in item.dest.parts for item in plan))
