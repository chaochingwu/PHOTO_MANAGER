"""Integrated naming + publication uses the existing no-overwrite engines."""
import ast
import tempfile
import unittest
from pathlib import Path
from naming_profiles import NamingProfiles, profile_namer, validate_profile
from import_export import ImportExportManager
from organize import RecoverableOrganizer, preview_organize
from safe_file_engine import SafeFileEngine, SafetyError

class ArchiveWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.source=self.root/'incoming';self.source.mkdir();self.dest=self.root/'library';self.dest.mkdir()
        self.engine=SafeFileEngine(self.root/'state');self.photo=self.source/'IMG_0001.jpg';self.photo.write_bytes(b'photo data')
        self.profile={'template':'%D_旅行_%N','start':7,'digits':4,'layout':3,'date_override':'2024-02-29'}
    def test_template_with_directory_and_custom_number(self):
        n=profile_namer(self.profile)
        self.assertEqual(Path(n(self.photo,0,None)),Path('2024/02/2024-02-29_旅行_0007.jpg'))
        self.assertEqual(Path(n(self.photo,1,None)).stem,'2024-02-29_旅行_0008')
    def test_original_stem_and_legacy_rules(self):
        n=profile_namer({'template':'*_%N','layout':1,'prefix':'P_','old':'IMG','replacement':'DSC','suffix':'_S','rules':[{'kind':'upper'}]})
        self.assertEqual(n(self.photo,0,None),'P_DSC_0001_001_S.jpg')
    def test_actual_date_and_unknown_date_refusal(self):
        n=profile_namer({'template':'%D_%N','layout':2})
        self.assertEqual(Path(n(self.photo,0,'2025:03:04 12:00:00')),Path('2025/2025-03-04/2025-03-04_001.jpg'))
        with self.assertRaises(ValueError):n(self.photo,0,None)
    def test_bad_template(self):
        for template in ('../%N','folder/%N','folder\\%N','CON','x?%N','   '):
            with self.subTest(template=template),self.assertRaises(Exception):validate_profile({'template':template})
        for p in ({'start':-1},{'digits':0},{'digits':True}):
            with self.assertRaises(ValueError):validate_profile(p)
    def test_copy_archive_no_overwrite(self):
        m=ImportExportManager(self.dest,self.engine,profile_namer(self.profile));plan=m.preview_import([self.photo]);target=plan[0].dest
        target.parent.mkdir(parents=True);target.write_bytes(b'existing')
        plan=m.preview_import([self.photo]);self.assertNotEqual(plan[0].dest,target)
        self.assertEqual(self.photo.read_bytes(),b'photo data');self.assertEqual(target.read_bytes(),b'existing')
        m.execute_import(plan);self.assertEqual(plan[0].dest.read_bytes(),b'photo data');self.assertEqual(self.photo.read_bytes(),b'photo data')
    def test_move_archive_and_undo(self):
        m=RecoverableOrganizer(self.engine);plan=preview_organize([self.photo],self.dest,profile_namer(self.profile),native=True,number_conflicts=True)
        self.assertTrue(self.photo.exists());self.assertFalse(plan[0].dest.exists())
        log,rows=m.execute(plan);self.assertEqual(len(rows),1);self.assertFalse(self.photo.exists());self.assertEqual(plan[0].dest.read_bytes(),b'photo data')
        self.assertEqual(len(m.undo(log)),1);self.assertEqual(self.photo.read_bytes(),b'photo data');self.assertFalse(plan[0].dest.exists())
    def test_move_inside_selected_library(self):
        p=self.dest/'photo.jpg';p.write_bytes(b'photo')
        plan=preview_organize([p],self.dest,profile_namer(self.profile),native=True,in_place=True)
        self.assertEqual(plan[0].dest.parent,self.dest/'2024'/'02')
    def test_live_photo_uses_one_sequence(self):
        a=self.source/'IMG_0002.heic';b=self.source/'IMG_0002.mov';a.write_bytes(b'heic');b.write_bytes(b'mov')
        plan=ImportExportManager(self.dest,self.engine,profile_namer(self.profile)).preview_import([a,b]);self.assertEqual(plan[0].dest.stem,plan[1].dest.stem)
    def test_profiles_keep_rules_not_destination_or_mode(self):
        store=NamingProfiles(self.root/'profiles.json');store.save('new',self.profile);self.assertEqual(store.load()['new'],validate_profile(self.profile))
        for k in ('destination','operation','move'):
            with self.assertRaises(ValueError):store.save('bad',{k:True})
    def test_menu_action_dispatches_one_plan_without_pre_rename(self):
        tree=ast.parse(Path(__file__).with_name('main.py').read_text(encoding='utf-8'));browser=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Browser');method=next(n for n in browser.body if isinstance(n,ast.FunctionDef) and n.name=='archive_selected')
        calls={n.func.attr for n in ast.walk(method) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)}
        self.assertTrue({'naming_dialog','copy_plan','organize_plan'}<=calls);self.assertFalse({'apply_rename','rename_batch'}&calls)
