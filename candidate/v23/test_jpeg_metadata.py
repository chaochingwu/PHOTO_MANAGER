import tempfile,unittest,zipfile,json,struct
from pathlib import Path
from PIL import Image
from safe_file_engine import SafeFileEngine, SafetyError,compute_sha256
from jpeg_metadata import edit_bytes,without_exif,publish_edit,read_values,exif_span
from import_export import ImportExportManager,build_jpeg_with_exif

class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.root=Path(self.t.name);self.engine=SafeFileEngine(self.root/'state');self.src=self.root/'a.jpg';self.dst=self.root/'b.jpg'
    def fresh(self):Image.new('RGB',(100,70),'blue').save(self.src,quality=87)
    def test_new_exif(self):
        self.fresh(); before=self.src.read_bytes();op=publish_edit(self.src,self.dst,self.engine,captured='2020:02:29 01:02:03',gps=(-24.8,-121.1));self.assertEqual(read_values(self.dst)[0],'2020:02:29 01:02:03');self.assertAlmostEqual(read_values(self.dst)[1][0],-24.8,7);self.assertAlmostEqual(read_values(self.dst)[1][1],-121.1,7);self.assertEqual(without_exif(self.dst.read_bytes()),before);self.assertEqual(self.src.read_bytes(),before);self.assertNotEqual(op['sha256'],op['original_sha256'])
    def test_big_endian_preserved(self):
        build_jpeg_with_exif(self.src);original=self.src.read_bytes();publish_edit(self.src,self.dst,self.engine,captured='2021:05:01 12:00:00'); old=exif_span(original)[2];new=exif_span(self.dst.read_bytes())[2];self.assertEqual(old[8:],new[8:len(old)]);self.assertEqual(without_exif(original),without_exif(self.dst.read_bytes()));self.assertEqual(read_values(self.src)[1],read_values(self.dst)[1]);
        with Image.open(self.dst) as im:self.assertEqual(im.getexif().get(271),'PhotoCam');self.assertEqual(im.getexif().get_ifd(0x8769)[0x9004],'2026:11:15 10:30:00')
    def test_orientation_icc_xmp_and_pixels(self):
        ex=Image.Exif();ex[274]=6;ex[271]='Camera';ex[0x8769]={0x9003:'2019:01:01 00:00:00',0x927c:b'opaque maker note',0x829a:0.01};Image.new('RGB',(17,23),'red').save(self.src,exif=ex,icc_profile=b'ICC TEST',xmp=b'<xmp>Keep</xmp>',progressive=True);publish_edit(self.src,self.dst,self.engine,captured='2022:01:01 12:34:56',gps=(0,0));self.assertEqual(without_exif(self.src.read_bytes()),without_exif(self.dst.read_bytes()));
        with Image.open(self.src) as a,Image.open(self.dst) as b:self.assertEqual(a.tobytes(),b.tobytes());self.assertEqual(b.getexif()[274],6);self.assertEqual(a.info.get('icc_profile'),b.info.get('icc_profile'));self.assertEqual(b.getexif().get_ifd(0x8769)[0x927c],b'opaque maker note')
    def test_missing_only_preserves_existing(self):
        build_jpeg_with_exif(self.src);r=publish_edit(self.src,self.dst,self.engine,captured='2020:01:01 00:00:00',gps=(1,2),missing_only=True);self.assertFalse(r['metadata_changed']);self.assertEqual(self.src.read_bytes(),self.dst.read_bytes())
    def test_invalid_and_collision(self):
        self.fresh();h=compute_sha256(self.src)
        for kwargs in ({'captured':'2021:02:29 00:00:00'},{'gps':(91,1)},{'gps':(float('nan'),1)},{'captured':'2020:01:01 00:00:00','expected_sha':'bad'}):
            with self.assertRaises(SafetyError):publish_edit(self.src,self.dst,self.engine,**kwargs)
            self.assertFalse(self.dst.exists())
        self.dst.write_bytes(b'keep')
        with self.assertRaises(SafetyError):publish_edit(self.src,self.dst,self.engine,gps=(1,2))
        self.assertEqual(self.dst.read_bytes(),b'keep');self.assertEqual(compute_sha256(self.src),h)
    def test_duplicate_exif_block(self):
        build_jpeg_with_exif(self.src);d=self.src.read_bytes();a,b,_=exif_span(d);bad=d[:b]+d[a:b]+d[b:]
        with self.assertRaises(SafetyError):edit_bytes(bad,gps=(1,2))
    def test_takeout_opt_in(self):
        self.fresh();zipname=self.root/'takeout.zip'
        with zipfile.ZipFile(zipname,'w') as z:
            z.write(self.src,'Photos/a.jpg');z.writestr('Photos/a.jpg.json',json.dumps({'photoTakenTime':{'timestamp':'1577836800'},'geoDataExif':{'latitude':24.8,'longitude':121.1}}));z.writestr('Photos/b.mov',b'video');z.writestr('Photos/b.mov.json',json.dumps({'photoTakenTime':{'timestamp':'1577836800'}}))
        old=compute_sha256(zipname);r=ImportExportManager(self.root/'out',self.engine).import_takeout([zipname],restore_metadata=True);j=next(x for x in r if x['dest'].endswith('.JPG'));m=next(x for x in r if x['dest'].endswith('.mov'));self.assertTrue(j['metadata_changed']);self.assertEqual(read_values(j['dest'])[0],'2020:01:01 00:00:00');self.assertAlmostEqual(read_values(j['dest'])[1][1],121.1,7);self.assertEqual(without_exif(Path(j['dest']).read_bytes()),self.src.read_bytes());self.assertIn('非 JPEG',m['warning']);self.assertEqual(compute_sha256(zipname),old)
    def test_invalid_ifd_and_mpf(self):
        build_jpeg_with_exif(self.src);data=self.src.read_bytes();a,b,t=exif_span(data);bad=bytearray(data);bad[a+14:a+18]=b'\xff'*4
        with self.assertRaises(SafetyError):edit_bytes(bytes(bad),captured='2021:01:01 00:00:00')
        mpf=data[:2]+b'\xff\xe2\x00\x06MPF\x00'+data[2:]
        with self.assertRaises(SafetyError):edit_bytes(mpf,gps=(1,2))
    def test_large_exif_rejected(self):
        self.fresh();d=self.src.read_bytes();tiff=b'II*\x00\x08\x00\x00\x00\x00\x00\x00\x00\x00\x00';raw=b'Exif\x00\x00'+tiff+b'\x00'*(65520-len(tiff)-6);d=d[:2]+b'\xff\xe1'+struct.pack('>H',len(raw)+2)+raw+d[2:]
        with self.assertRaises(SafetyError):edit_bytes(d,gps=(1,2))
    def test_takeout_no_sidecar_does_not_invent_capture(self):
        ex=Image.Exif();ex[306]='2020:01:01 01:01:01';Image.new('RGB',(10,10)).save(self.src,exif=ex);zpath=self.root/'a.zip'
        with zipfile.ZipFile(zpath,'w') as z:z.write(self.src,'Photos/a.jpg')
        r=ImportExportManager(self.root/'out',self.engine).import_takeout([zpath],restore_metadata=True);self.assertFalse(r[0]['metadata_changed']);self.assertEqual(Path(r[0]['dest']).read_bytes(),self.src.read_bytes())
