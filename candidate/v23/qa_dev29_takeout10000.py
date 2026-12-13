from qa_metrics import track
track()
import hashlib,io,json,tempfile,time,zipfile
from pathlib import Path
from PIL import Image
from takeout import TakeoutWorkspace
out=Path('gui-qa/stress-takeout10000.json')
out.parent.mkdir(parents=True,exist_ok=True)
report={'status':'RUNNING','fixture':'10000 synthetic JPEGs; JSON sidecars split across two archives','limits':'local synthetic ZIP extraction and sidecar matching, not complete publishing or real Google export'}
def digest(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
try:
    with tempfile.TemporaryDirectory(prefix='pm_takeout10000_') as tmp:
        root=Path(tmp);a=root/'part1.zip';b=root/'part2.zip'
        image=io.BytesIO();Image.new('RGB',(12,12)).save(image,format='JPEG')
        payload=image.getvalue();count=10000
        def data(i):return json.dumps({'photoTakenTime':{'timestamp':str(1700000000+i)},'geoDataExif':{'latitude':24.8,'longitude':121.0}})
        def name(i):return f'Takeout/Google Photos/Album/long_photo_filename_{i:06d}.jpg'
        start=time.perf_counter()
        with zipfile.ZipFile(a,'w',compression=zipfile.ZIP_DEFLATED) as z:
            for i in range(count):z.writestr(name(i),payload+i.to_bytes(4,'big'))
        with zipfile.ZipFile(b,'w',compression=zipfile.ZIP_DEFLATED) as z:
            for i in range(count-2):
                suffix='.json' if i%2 else '.supplemental-metadata.json'
                z.writestr(name(i)+suffix,data(i))
            # One ambiguous exact pair and one missing JSON.
            z.writestr(name(count-2)+'.json',data(count-2))
            z.writestr(name(count-2)+'.supplemental-metadata.json',data(count-2))
        original=(digest(a),digest(b))
        report['fixture_seconds']=time.perf_counter()-start
        start=time.perf_counter()
        import datetime as dt
        with TakeoutWorkspace([a,b]) as ws:
            report['extract_and_match_seconds']=time.perf_counter()-start
            assert len(ws.items)==count
            seen=set()
            for item in ws.items:
                i=int(Path(item.logical_path).stem.rsplit('_',1)[1]);seen.add(i)
                assert item.path.read_bytes()==payload+i.to_bytes(4,'big')
                if i<count-2:
                    expected=dt.datetime.fromtimestamp(1700000000+i,dt.timezone.utc).strftime('%Y:%m:%d %H:%M:%S')
                    assert item.captured==expected and item.gps==(24.8,121.0) and item.sidecar is not None and not item.warning
                else:
                    assert item.sidecar is None and item.captured is None and item.gps is None
                    assert item.warning==('Ambiguous JSON' if i==count-2 else '')
            assert seen==set(range(count))
            staged=Path(ws._tmp.name)
        assert not staged.exists()
        assert (digest(a),digest(b))==original
        report.update(status='PASS',media=count,matched=count-2,ambiguous=1,missing=1,source_zip_unchanged=True,staging_cleaned=True)
except BaseException as exc:
    report.update(status='FAIL',error=repr(exc));raise
finally:
    out.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print('DEV29 Takeout',json.dumps(report),flush=True)

