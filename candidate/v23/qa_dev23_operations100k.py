from qa_metrics import track
track()
import hashlib,io,json,tempfile,time
from pathlib import Path
from threading import Event
from PIL import Image
from auto_dedup import plan_duplicates,recycle_duplicates
from folder_backup import backup
from recycle_backend import recycle_only

out=Path('gui-qa/stress100k-operations.json')
out.parent.mkdir(parents=True,exist_ok=True)
report={'fixture':'100000 generated tiny JPEG files, 90000 unique content and 10000 exact duplicate copies','limits':'isolated Windows CI synthetic media; not physical USB, real file sizes, or user library','status':'RUNNING','phases':{}}
def record(name,**values):
    report['phases'][name]=values
    out.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(name,json.dumps(values),flush=True)
def elapsed(start):return round(time.perf_counter()-start,3)
def progress(label,stop=None,stop_after=None):
    last=[-1]
    def update(n,total,p):
        if stop is not None and n>=stop_after:stop.set()
        bucket=n//10000
        if bucket>last[0]:
            last[0]=bucket
            print(label,n,total,flush=True)
    return update
try:
    with tempfile.TemporaryDirectory(prefix='pm_dev23_') as tmp:
        root=Path(tmp).resolve();src=root/'source';dst=root/'backup'
        src.mkdir();dst.mkdir()
        preferred=src/'primary';preferred.mkdir()
        copies=src/'duplicates';copies.mkdir()
        (src/'empty'/'nested').mkdir(parents=True)
        buf=io.BytesIO();Image.new('RGB',(12,12),(45,80,120)).save(buf,format='JPEG',quality=80)
        jpeg=buf.getvalue()
        def content(i):return jpeg+i.to_bytes(8,'big')
        def make(parent,i,payload):
            p=parent/f'{i//1000:03d}'/f'photo_{i:06d}.jpg'
            p.write_bytes(payload)
            return p
        start=time.perf_counter()
        for i in range(90):(preferred/f'{i:03d}').mkdir()
        for i in range(10):(copies/f'{i:03d}').mkdir()
        originals=[make(preferred,i,content(i)) for i in range(90000)]
        duplicates=[make(copies,i,content(i)) for i in range(10000)]
        paths=originals+duplicates
        record('fixture',count=len(paths),seconds=elapsed(start),bytes_per_file=len(content(0)))
        # Cancel during first backup; completed copies remain and the
        # subsequent full run must continue without overwriting them.
        stop=Event();start=time.perf_counter()
        partial=backup(src,dst,cancel=stop,progress=progress('backup-cancel',stop,1000))
        assert partial.stopped and not partial.errors and 0<partial.copied<100000,vars(partial)
        partial_files=list(dst.rglob('*.jpg'))
        assert len(partial_files)==partial.copied
        assert not list(dst.rglob('.prismora_backup_*'))
        for p in partial_files:
            assert p.read_bytes()==(src/p.relative_to(dst)).read_bytes()
        record('backup_cancel',seconds=elapsed(start),copied=partial.copied,stopped=partial.stopped)
        start=time.perf_counter()
        resumed=backup(src,dst,progress=progress('backup-resume'))
        assert not resumed.stopped and not resumed.errors,vars(resumed)
        assert resumed.total==100000 and resumed.identical==partial.copied and resumed.copied+resumed.identical==100000,vars(resumed)
        assert (dst/'empty'/'nested').is_dir()
        assert not list(dst.rglob('.prismora_backup_*'))
        record('backup_resume',seconds=elapsed(start),total=resumed.total,copied=resumed.copied,identical=resumed.identical,directories=resumed.directories)
        start=time.perf_counter()
        expected={p.relative_to(src) for p in paths}
        actual={p.relative_to(dst) for p in dst.rglob('*.jpg')}
        assert actual==expected
        for i,p in enumerate(originals):
            b=content(i)
            assert p.read_bytes()==b and (dst/p.relative_to(src)).read_bytes()==b
        for i,p in enumerate(duplicates):
            b=content(i)
            assert p.read_bytes()==b and (dst/p.relative_to(src)).read_bytes()==b
        record('backup_verify',seconds=elapsed(start),verified=100000,source_unchanged=True,empty_folders=True)
        # Second run validates the repeat backup contract at scale.
        start=time.perf_counter()
        again=backup(src,dst,progress=progress('backup-repeat'))
        assert not again.errors and not again.stopped and again.total==100000 and again.identical==100000 and again.copied==0 and again.versioned==0,vars(again)
        record('backup_repeat',seconds=elapsed(start),identical=again.identical,copied=again.copied)
        # Full SHA-based duplicate plan must choose every preferred
        # original, not merely group on file size or similar names.
        start=time.perf_counter()
        plan=plan_duplicates(paths,preferred,progress=progress('dedup-plan'))
        wanted={p:(originals[i],hashlib.sha256(content(i)).hexdigest()) for i,p in enumerate(duplicates)}
        observed={p:(keep,digest) for p,keep,digest in plan}
        assert len(plan)==10000 and observed==wanted
        assert all(p.is_file() for p in paths)
        record('dedup_plan',seconds=elapsed(start),input_files=100000,duplicates=len(plan),keepers=90000,exact_match=True)
        # Native recycle is exercised only on isolated generated QA
        # copies; no permanent delete and no test double in this gate.
        start=time.perf_counter()
        moved,errors=recycle_duplicates(plan,recycle_only,progress=progress('dedup-recycle'))
        record('dedup_native_recycle',seconds=elapsed(start),moved=len(moved),errors=len(errors),first_errors=[(str(p),e) for p,e in errors[:10]])
        assert not errors and set(moved)==set(duplicates)
        assert not any(p.exists() for p in duplicates)
        for i,p in enumerate(originals):
            assert p.read_bytes()==content(i)
        assert {p.relative_to(dst) for p in dst.rglob('*.jpg')}==expected
        record('final_verify',originals=90000,duplicate_copies_recycled=10000,backup_files=100000,original_bytes_verified=True)
        report['status']='PASS'
        out.write_text(json.dumps(report,indent=2),encoding='utf-8')
except BaseException as exc:
    report['status']='FAIL'
    report['error']=repr(exc)
    out.write_text(json.dumps(report,indent=2),encoding='utf-8')
    raise

