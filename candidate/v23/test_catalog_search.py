import hashlib
import os
from unittest.mock import patch
from safe_file_engine import SafetyError
import tempfile
import threading
import unittest
from pathlib import Path
from catalog_db import CatalogDatabase
from catalog_search import (search_text, split_tags, matching_keys, favorite_paths,
                            file_matches, path_key, tag_paths, scan_tag_catalog)

class CatalogSearchTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.state=self.root/'state';self.db=CatalogDatabase(self.state/'catalog.sqlite');self.addCleanup(self.db.close)
        self.a=self.root/'a.jpg';self.b=self.root/'other'/'b.jpg';self.c=self.root/'美女-未標記.jpg';self.d=self.root/'d.jpg'
        self.b.parent.mkdir()
        for p in (self.a,self.b,self.c,self.d):p.write_bytes(p.name.encode())
        self.db.batch_update([self.a,self.b],add_tags=['美女','ＡＢＣ','旅行_100%'],favorite=True,rating=4)
        self.db.batch_update([self.d],add_tags=['風景','Straße'])
    def test_chinese_tag_partial_current_folder_and_filename(self):
        keys=matching_keys(self.db.conn,' 女 ')
        self.assertEqual(keys,{path_key(self.a),path_key(self.b)})
        self.assertEqual([p for p in (self.a,self.c,self.d) if file_matches(p,search_text('美女'),keys)],[self.a,self.c])
    def test_multiple_tag_delimiters(self):
        self.assertEqual(split_tags(' 美女,旅行，攝影、 美女 , '),['美女','旅行','攝影'])
    def test_casefold_and_fullwidth(self):
        self.assertEqual(matching_keys(self.db.conn,' abc '),{path_key(self.a),path_key(self.b)})
        self.assertEqual(matching_keys(self.db.conn,'STRASSE'),{path_key(self.d)})
    def test_literal_search_and_empty(self):
        for term in ('%','_','旅行_100%'):
            self.assertEqual(len(tag_paths(self.db.conn,term)),2)
        for term in ('','  ','" OR 1=1 --','不存在'):
            self.assertEqual(tag_paths(self.db.conn,term),[])
    def test_favorite_combination(self):
        self.assertEqual(favorite_paths(self.db.conn),{path_key(self.a),path_key(self.b)})
        self.assertNotIn(path_key(self.d),favorite_paths(self.db.conn))
    def test_refresh_and_persistence(self):
        self.assertNotIn(path_key(self.d),matching_keys(self.db.conn,'美女'))
        before=self.d.read_bytes()
        self.db.batch_update([self.d],add_tags=['美女'])
        self.assertIn(path_key(self.d),matching_keys(self.db.conn,'美女'))
        with CatalogDatabase(self.db.db_path) as reopened:
            self.assertIn(path_key(self.d),matching_keys(reopened.conn,'美女'))
            self.assertEqual(reopened.get_photo(self.a)['rating'],4)
        self.assertEqual(self.d.read_bytes(),before)
    def test_global_read_only_offline_and_protected(self):
        missing=self.root/'missing.jpg'; internal=self.state/'internal.jpg';internal.write_bytes(b'internal')
        recovery=self.root/'.PHOTO_MANAGER_RECOVERY'/'old.jpg';recovery.parent.mkdir();recovery.write_bytes(b'recovery')
        self.db.batch_update([missing,internal,recovery],add_tags=['美女'])
        before={p:hashlib.sha256(p.read_bytes()).hexdigest() for p in (self.a,self.b,self.c,self.d,internal,recovery)}
        paths,stats,unavailable=scan_tag_catalog(self.db.db_path,'美女',{'.jpg'},self.state)
        self.assertEqual(set(paths),{self.a.resolve(),self.b.resolve()});self.assertEqual(set(stats),set(map(str,paths)));self.assertEqual(unavailable,3)
        self.assertEqual(before,{p:hashlib.sha256(p.read_bytes()).hexdigest() for p in before})
        self.assertEqual(len(tag_paths(self.db.conn,'美女')),5)
    def test_global_cancel(self):
        e=threading.Event();e.set()
        self.assertEqual(scan_tag_catalog(self.db.db_path,'美女',{'.jpg'},self.state,e),([],{},0))
    def test_replaced_directory_link_not_followed(self):
        original=self.b.parent;new=self.root/'moved';original.rename(new)
        try:original.symlink_to(new,target_is_directory=True)
        except OSError:self.skipTest('symlink unavailable')
        paths,_,unavailable=scan_tag_catalog(self.db.db_path,'美女',{'.jpg'},self.state)
        self.assertEqual(paths,[self.a.resolve()]);self.assertEqual(unavailable,1)

    def test_scanned_parent_cache_is_scoped_and_matches_catalogue(self):
        parents={};keys=matching_keys(self.db.conn,'美女')
        self.assertIn(path_key(self.a,scanned_parents=parents),keys)
        self.assertIn(path_key(self.b,scanned_parents=parents),keys)
        self.assertNotIn(path_key(self.d,scanned_parents=parents),keys)
        self.assertEqual(len(parents),2)
        self.assertTrue(file_matches(self.a,search_text('美女'),keys,scanned_parents=parents))
    def test_empty_tag_keys_and_catalogue_reads_do_not_resolve_paths(self):
        with patch.object(type(self.root),'resolve',side_effect=AssertionError('unexpected resolve')):
            self.assertFalse(file_matches(self.a,'不存在',set()))
            self.assertEqual(len(matching_keys(self.db.conn,'美女')),2)
            self.assertEqual(len(favorite_paths(self.db.conn)),2)
    def test_protected_root_link_fails_closed(self):
        alias=self.root/'alias-state'
        try:alias.symlink_to(self.state,target_is_directory=True)
        except OSError:self.skipTest('symlink unavailable')
        with self.assertRaises(SafetyError):
            scan_tag_catalog(self.db.db_path,'美女',{'.jpg'},alias)
    @unittest.skipUnless(os.name=='nt','Windows 8.3 alias test')
    def test_windows_short_alias_matches_and_excludes_protected(self):
        import ctypes
        from ctypes import wintypes
        fn=ctypes.WinDLL('kernel32',use_last_error=True).GetShortPathNameW
        fn.argtypes=[wintypes.LPCWSTR,wintypes.LPWSTR,wintypes.DWORD]
        fn.restype=wintypes.DWORD
        def short(p):
            long=str(p.resolve());size=fn(long,None,0)
            if not size:self.skipTest('8.3 alias not available')
            buf=ctypes.create_unicode_buffer(size)
            if not fn(long,buf,size):self.skipTest('8.3 alias not available')
            return Path(buf.value)
        alias=short(self.state)
        if str(alias).casefold()==str(self.state.resolve()).casefold():
            self.skipTest('filesystem did not provide a distinct short name')
        internal=self.state/'internal.jpg';internal.write_bytes(b'internal')
        self.db.batch_update([internal],add_tags=['美女'])
        self.assertEqual(path_key(short(self.a)),path_key(self.a.resolve()))
        self.assertIn(path_key(short(self.a)),matching_keys(self.db.conn,'美女'))
        paths,_,unavailable=scan_tag_catalog(self.db.db_path,'美女',{'.jpg'},alias)
        self.assertEqual(set(paths),{self.a.resolve(),self.b.resolve()})
        self.assertEqual(unavailable,1)

if __name__=='__main__':unittest.main()
