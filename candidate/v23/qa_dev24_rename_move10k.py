from qa_metrics import track
track()
import hashlib,json,tempfile,time
from pathlib import Path
from unittest.mock import patch
from catalog_db import CatalogDatabase
from inplace_rename import plan_names,execute
from safe_move import move_files

out=Path('gui-qa/stress10k-rename-move.json')
out.parent.mkdir(parents=True,exist_ok=True)
report={'status':'RUNNING','fixture':'10000 indexed generated files; destination initially contains 10000 unrelated files','phases':{},'limits':'Windows isolated CI; in-process rollback only; not physical USB or power-loss recovery'}
def record(name,**values):
    report['phases'][name]=values
    out.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(name,json.dumps(values),flush=True)
def elapsed(t):return round(time.perf_counter()-t,3)
try:
    with tempfile.TemporaryDirectory(prefix='pm_dev24_') as tmp:
        root=Path(tmp).resolve()
        src=root/'source';dst=root/'destination'
        src.mkdir();dst.mkdir()
        count=10000
        start=time.perf_counter()
        paths=[];ids=[]
        def content(i):return b'PRISMORA QA '+i.to_bytes(8,'big')
        with CatalogDatabase(root/'catalog.sqlite') as db:
            for i in range(count):
                p=src/f'photo_{i:05d}.jpg';p.write_bytes(content(i));paths.append(p)
                q=dst/f'occupied_{i:05d}.jpg';q.write_bytes(b'unrelated '+i.to_bytes(8,'big'))
                ids.append(db.register_photo(p,sha256=hashlib.sha256(content(i)).hexdigest(),rating=i%6,favorite=(i%3==0),tags=['qa',f'group-{i%10}']))
            record('fixture',files=count,existing_destination=count,seconds=elapsed(start))
            start=time.perf_counter()
            pairs=plan_names(paths,[f'renamed_{i:05d}' for i in range(count)])
            assert len(pairs)==count
            record('rename_plan',seconds=elapsed(start),files=len(pairs))
            start=time.perf_counter()
            done=execute(pairs,db)
            assert len(done)==count
            renamed=[q for p,q in pairs]
            assert not any(p.exists() for p in paths)
            assert len(list(src.iterdir()))==count
            record('rename_execute',seconds=elapsed(start),files=len(done))
            def verify(folder):
                for i in range(count):
                    p=folder/f'renamed_{i:05d}.jpg'
                    assert p.read_bytes()==content(i)
                    rec=db.get_photo(p)
                    assert rec is not None and rec['photo_id']==ids[i]
                    assert rec['rating']==i%6 and bool(rec['favorite'])==(i%3==0)
                    assert set(rec['tags'])=={'qa',f'group-{i%10}'}
                    assert rec['sha256']==hashlib.sha256(content(i)).hexdigest()
            start=time.perf_counter();verify(src)
            record('rename_verify',seconds=elapsed(start),bytes_and_metadata=count)
            # Confirm all 10k destination checks use one enumeration.
            real_iterdir=Path.iterdir;scans=[0]
            def counted(p):
                if p==dst:scans[0]+=1
                return real_iterdir(p)
            start=time.perf_counter()
            with patch.object(Path,'iterdir',counted):
                moved=move_files(renamed,dst,db)
            assert len(moved)==count and scans[0]==1,(len(moved),scans)
            assert not list(src.iterdir())
            record('move_execute',seconds=elapsed(start),files=len(moved),destination_enumerations=scans[0])
            start=time.perf_counter();verify(dst)
            for i in range(count):
                assert (dst/f'occupied_{i:05d}.jpg').read_bytes()==b'unrelated '+i.to_bytes(8,'big')
            assert len(list(dst.iterdir()))==2*count
            assert not any(db.get_photo(p) for p in renamed)
            record('move_verify',seconds=elapsed(start),bytes_and_metadata=count,preexisting_unchanged=count)
            # Late collision after preflight: native Windows rename
            # refuses overwrite, transaction rolls back earlier move.
            a=src/'late_a.jpg';b=src/'late_b.jpg'
            a.write_bytes(b'a');b.write_bytes(b'b')
            aid=db.register_photo(a,rating=3);bid=db.register_photo(b,rating=2)
            import os
            def race(old,new):
                if old==b:(dst/'late_b.jpg').write_bytes(b'external')
                os.rename(old,new)
            try:move_files([a,b],dst,db,rename=race)
            except OSError:pass
            else:raise AssertionError('late collision accepted')
            assert a.read_bytes()==b'a' and b.read_bytes()==b'b'
            assert (dst/'late_b.jpg').read_bytes()==b'external' and not (dst/'late_a.jpg').exists()
            assert db.get_photo(a)['photo_id']==aid and db.get_photo(b)['photo_id']==bid
            record('late_collision_rollback',result='PASS')
        report['status']='PASS'
        out.write_text(json.dumps(report,indent=2),encoding='utf-8')
except BaseException as exc:
    report['status']='FAIL';report['error']=repr(exc)
    out.write_text(json.dumps(report,indent=2),encoding='utf-8')
    raise

