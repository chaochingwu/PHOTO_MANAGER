import unittest,tempfile
from pathlib import Path
from PIL import Image
from safe_file_engine import SafeFileEngine,SafetyError
from duplicate_recovery import DuplicateRecovery
from thumbnail_cache import ThumbnailCache
from naming import NamingPresets,chain_namer,preview_name,validate_rules
class Beta3(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.a=self.root/'a.jpg';self.b=self.root/'b.jpg';self.a.write_bytes(b'abc');self.b.write_bytes(b'abc');self.d=DuplicateRecovery(SafeFileEngine(self.root/'state'))
    def test_keep_one(self):
        with self.assertRaises(SafetyError):self.d.preview([(self.a,self.b)],[self.a,self.b])
        self.assertTrue(self.a.exists() and self.b.exists())
    def test_remove_restore(self):
        log,n=self.d.execute(self.d.preview([(self.a,self.b)],[self.b]));self.assertEqual(n,1);self.assertFalse(self.b.exists());self.assertEqual(self.a.read_bytes(),b'abc');self.assertEqual(self.d.undo(log),1);self.assertEqual(self.b.read_bytes(),b'abc');self.assertEqual(self.d.undo(log),0)
    def test_changed_keep(self):
        plan=self.d.preview([(self.a,self.b)],[self.b]);self.a.write_bytes(b'changed');self.assertRaises(SafetyError,self.d.execute,plan);self.assertTrue(self.b.exists())
    def test_changed_source(self):
        plan=self.d.preview([(self.a,self.b)],[self.b]);self.b.write_bytes(b'changed');self.assertRaises(SafetyError,self.d.execute,plan);self.assertEqual(self.b.read_bytes(),b'changed')
    def test_restore_collision(self):
        log,_=self.d.execute(self.d.preview([(self.a,self.b)],[self.b]));self.b.write_bytes(b'new');self.assertRaises(SafetyError,self.d.undo,log);self.assertEqual(self.b.read_bytes(),b'new')
    def test_not_in_group(self):self.assertRaises(SafetyError,self.d.preview,[(self.a,self.b)],[self.root/'c.jpg'])
    def test_presets(self):
        p=NamingPresets(self.root/'presets.json');r=[{'kind':'prefix','value':'旅遊_'},{'kind':'number','start':5,'step':2,'width':3}];p.save('旅行',r);self.assertEqual(p.load()['旅行'],r);self.assertEqual(chain_namer(r,dated=False)(self.a,1,None),'旅遊_a_007.jpg')
    def test_move(self):self.assertEqual(preview_name('abcdef.jpg',[{'kind':'move','position':1,'count':2,'target':3}]),'adebcf.jpg')
    def test_invalid_rules(self):
        for r in [[{'kind':'number','width':999}],[{'kind':'regex','pattern':'['}],[{'kind':'unknown'}]]:self.assertRaises(ValueError,validate_rules,r)
    def test_persistent_cache(self):
        p=self.root/'pic.png';Image.new('RGB',(120,90),'red').save(p);c=ThumbnailCache(self.root/'cache.sqlite');x=c.get(p,64);before=p.read_bytes();c2=ThumbnailCache(c.path);self.assertEqual(c2.get(p,64),x);self.assertEqual(p.read_bytes(),before);Image.new('RGB',(120,90),'blue').save(p);self.assertNotEqual(c.get(p,64),x)
    def test_cache_limit(self):
        c=ThumbnailCache(self.root/'cache.sqlite',max_bytes=200)
        for i in range(3):
            p=self.root/f'{i}.png';Image.new('RGB',(64,64),(i*30,80,100)).save(p);c.get(p,64)
        with c.connect() as db:self.assertLessEqual(db.execute('SELECT COALESCE(SUM(length(png)),0) FROM thumbs').fetchone()[0],200)

    def test_preserve_live_photo(self):
        p=self.root/'live.heic';q=self.root/'other.heic';p.write_bytes(b'photo');q.write_bytes(b'photo');p.with_suffix('.MOV').write_bytes(b'video');self.assertRaises(SafetyError,self.d.preview,[(p,q)],[p]);self.assertTrue(p.exists())
