import unittest,tempfile
from pathlib import Path
from naming_profiles import NamingProfiles,profile_namer,validate_profile
from import_export import ImportExportManager
from safe_file_engine import SafeFileEngine

class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.root=Path(self.t.name);self.store=NamingProfiles(self.root/'profiles.json')
    def test_roundtrip(self):
        p={'prefix':'家庭_','suffix':'_旅行','old':'2024','replacement':'2023','regex':False,'sequence':True,'dated':True,'layout':4,'custom':'Family/{YYYY}/{DATE}','date_override':'2024-02-29','rules':[{'kind':'number','start':5,'width':2}]}
        self.store.save('家庭',p);q=self.store.load()['家庭'];self.assertEqual(q,validate_profile(p));self.assertEqual(profile_namer(q)(Path('a.jpg'),0,None).replace('\\','/'),'Family/2024/2024-02-29/家庭_2023-02-29_001_旅行_001_05.JPG')
    def test_no_destructive_options(self):
        for k in ('remove_source','delete_source','destination','overwrite'):
            self.assertRaises(ValueError,self.store.save,'bad',{k:True})
        self.assertFalse(self.store.path.exists())
    def test_replace_explicit(self):
        self.store.save('A',{});before=self.store.path.read_bytes();self.assertRaises(ValueError,self.store.save,'A',{'prefix':'new'});self.assertEqual(before,self.store.path.read_bytes());self.store.save('A',{'prefix':'new'},replace=True);self.assertEqual(self.store.load()['A']['prefix'],'new')
    def test_delete_only_profile(self):
        photo=self.root/'photo.jpg';photo.write_bytes(b'abc');self.store.save('A',{});self.store.save('B',{});self.store.delete('A');self.assertEqual(list(self.store.load()),['B']);self.assertEqual(photo.read_bytes(),b'abc')
    def test_bad_templates(self):
        for x in ('../{YYYY}','C:/photos','/photos','{BOGUS}','{YYYY!r}','.PHOTO_MANAGER_RECOVERY/x','CON/{YYYY}'):
            with self.subTest(x=x):self.assertRaises(Exception,validate_profile,{'layout':4,'custom':x})
    def test_invalid_date_and_types(self):
        for p in ({'date_override':'2023-02-29'},{'dated':'false'},{'layout':True},{'layout':99},{'regex':True,'old':'['}):self.assertRaises(ValueError,validate_profile,p)
    def test_layouts_unknown(self):
        for i in range(8):
            n=profile_namer({'layout':i});self.assertIn('Unknown_Date',n(Path('p.jpg'),0,None))
        self.assertEqual(profile_namer({'layout':7})(Path('p.mov'),0,'2024:02:29').replace('\\','/'),'VIDEOS/2024/2024-02-29/2024-02-29_001.mov')
    def test_import_integration_live_pair(self):
        a=self.root/'IMG.heic';b=self.root/'IMG.mov';a.write_bytes(b'photo');b.write_bytes(b'video');dest=self.root/'out';m=ImportExportManager(dest,SafeFileEngine(self.root/'state'),profile_namer({'layout':4,'custom':'Trip/{YYYY}','date_override':'2024-02-29','prefix':'P_'}));plan=m.preview_import([a,b]);self.assertEqual(plan[0].dest.stem,plan[1].dest.stem);self.assertEqual(plan[0].dest.parent, dest/'Trip'/'2024');m.execute_import(plan);self.assertEqual(a.read_bytes(),b'photo');self.assertEqual(b.read_bytes(),b'video')
    def test_corrupt_store_preserved(self):
        self.store.path.write_text('{broken',encoding='utf-8');before=self.store.path.read_bytes();self.assertRaises(ValueError,self.store.save,'A',{});self.assertEqual(before,self.store.path.read_bytes())

    def test_location_category_roundtrip_and_legacy(self):
        old={'layout':4,'custom':'{YYYY}','date_override':'2024-02-29'}
        self.store.save('old',old)
        self.assertEqual(self.store.load()['old']['location'],'')
        self.assertEqual(profile_namer(old)(Path('a.jpg'),0,None).replace('\\','/'),'2024/2024-02-29_001.JPG')
        p={'layout':4,'custom':'{LOCATION}/{CATEGORY}/{DATE}','location':'竹北','category':'旅行','date_override':'2024-02-29'}
        self.store.save('travel',p)
        self.assertEqual(profile_namer(self.store.load()['travel'])(Path('a.jpg'),0,None).replace('\\','/'),'竹北/旅行/2024-02-29/2024-02-29_001.JPG')
        self.assertIn('Unknown_Location/Uncategorized/',profile_namer({'layout':4,'custom':'{LOCATION}/{CATEGORY}'})(Path('a.jpg'),0,None).replace('\\','/'))
    def test_unsafe_location_category(self):
        for field in ('location','category'):
            for value in ('../escape','C:/outside','A/B','A\\B','CON','.PHOTO_MANAGER_RECOVERY','bad?'):
                with self.subTest(field=field,value=value):
                    self.assertRaises(Exception,validate_profile,{'layout':4,'custom':'{LOCATION}/{CATEGORY}',field:value})
