from qa_metrics import track
track()
import hashlib,json,tempfile,time
from pathlib import Path
from threading import Event
from iphone_usb import IPhoneUSB,Device,MediaItem,publish_staged_media
from import_export import ImportExportManager
from safe_file_engine import SafeFileEngine,SafetyError
out=Path('gui-qa/stress-usb5000.json')
out.parent.mkdir(parents=True,exist_ok=True)
report={'status':'RUNNING','fixture':'5000 simulated USB media, 2000 HEIC/MOV pairs and 1000 JPEGs','limits':'local mock bridge, not physical iPhone or Shell CopyHere throughput','phases':{}}
def record(name,**v):
    report['phases'][name]=v;out.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(name,json.dumps(v),flush=True)
def payload(id):return hashlib.sha256(id.encode()).digest()
class Bridge:
    def __init__(self):self.cancel=Event()
    def __call__(self,r,timeout=0):
        assert r['op']=='copy'
        rows=[]
        for i in r['items']:
            assert not self.cancel.is_set()
            (Path(i['target'])/i['name']).write_bytes(payload(i['id']))
            rows.append({'id':i['id'],'size':i['size']})
        return rows
try:
    with tempfile.TemporaryDirectory(prefix='pm_usb5000_') as tmp:
        root=Path(tmp).resolve();dst=root/'destination';dst.mkdir()
        first=root/'stage1';second=root/'stage2';first.mkdir();second.mkdir()
        items=[]
        for i in range(2000):
            for ext in ('HEIC','MOV'):
                name=f'IMG_{i:05d}.{ext}';items.append(MediaItem(name,name,'DCIM/100APPLE',32))
        for i in range(2000,3000):
            name=f'IMG_{i:05d}.JPG';items.append(MediaItem(name,name,'DCIM/101APPLE',32))
        assert len(items)==5000
        device=Device('mock','iPhone simulation')
        engine=SafeFileEngine(root/'ops')
        manager=ImportExportManager(dst,engine,lambda p,i,d:p.name)
        def stage(folder):
            bridge=Bridge();return IPhoneUSB(bridge).stage(device,items,folder,dst,native_publish=True)
        t=time.perf_counter();paths,groups,hashes=stage(first)
        assert len(paths)==len(hashes)==5000
        record('first_stage',files=5000,seconds=time.perf_counter()-t)
        stop=Event()
        def cancel_after_group(phase,n,total,name):
            if phase=='安全匯入' and n>=1000:stop.set()
        t=time.perf_counter()
        try:publish_staged_media(manager,paths,groups,hashes,first,cancel=stop,progress=cancel_after_group)
        except SafetyError:
            assert stop.is_set()
        else:raise AssertionError('expected cancellation')
        published={p.name:p.read_bytes() for p in dst.iterdir() if p.is_file()}
        assert len(published)==1000
        assert sum(p.exists() for p in paths)==4000
        for name,content in published.items():
            assert content==payload(name)
            if name.endswith('.HEIC'):assert name[:-5]+'.MOV' in published
            if name.endswith('.MOV'):assert name[:-4]+'.HEIC' in published
        record('interrupted_publish',published=len(published),unpublished=4000,seconds=time.perf_counter()-t)
        t=time.perf_counter();paths2,groups2,hashes2=stage(second)
        record('retry_stage',files=len(paths2),seconds=time.perf_counter()-t)
        t=time.perf_counter()
        done,matched=publish_staged_media(manager,paths2,groups2,hashes2,second)
        assert len(done)==4000 and len(matched)==1000
        assert sum(p.exists() for p in paths2)==1000
        files={p.name:p.read_bytes() for p in dst.iterdir() if p.is_file()}
        expected={i.name:payload(i.id) for i in items}
        assert files==expected
        assert all(files[k]==v for k,v in published.items())
        record('retry_publish',published=len(done),skipped=len(matched),verified=len(files),seconds=time.perf_counter()-t)
        report['status']='PASS';out.write_text(json.dumps(report,indent=2),encoding='utf-8')
except BaseException as exc:
    report['status']='FAIL';report['error']=repr(exc)
    out.write_text(json.dumps(report,indent=2),encoding='utf-8')
    raise

