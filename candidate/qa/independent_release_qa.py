"""Release-candidate QA using newly generated files; no user data or permanent recycle fallback.
Run --engine-only on non-Windows development hosts. Full gate requires Windows.
"""
from pathlib import Path
import os, sys, tempfile, time, shutil
from collections import Counter
from PIL import Image, ImageDraw
from PIL.TiffImagePlugin import IFDRational
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'v23'))
from library_scan import scan_files, recycle_files
from catalog_db import CatalogDatabase
from safe_file_engine import SafeFileEngine, compute_sha256
from inplace_rename import plan_names, execute
from organize import preview_organize, RecoverableOrganizer
from folder_backup import backup
from import_export import ImportExportManager
from metadata_reader import read_metadata

ENGINE_ONLY = '--engine-only' in sys.argv

def fingerprints(paths):
    return {p: compute_sha256(p) for p in paths}

def timed(label, work):
    t=time.monotonic(); result=work(); print(f'RC1 QA {label}: {time.monotonic()-t:.3f}s',flush=True);return result

def actual_media(root, app=None):
    src, dst, imported, saved = (root/x for x in ('來源','重整','匯入','備份'))
    for p in (src,dst,imported,saved):p.mkdir()
    photos=[]
    for i in range(300):
        p=src/f'來源_{i%5}'/f'IMG_{i:04d}.jpg';p.parent.mkdir(exist_ok=True)
        size=(4032,3024) if i<6 else (640,480)
        im=Image.new('RGB',size,(i%256,(i*7)%256,(i*13)%256));ImageDraw.Draw(im).text((10,10),str(i),fill='white')
        ex=Image.Exif();ex[271]='PRISMORA QA';ex[272]='Generated fixture';ex[306]='2024:02:29 12:34:56';ex[274]=6 if i==0 else 1
        if i==0:ex[34853]={1:'N',2:(IFDRational(24),IFDRational(50),IFDRational(0)),3:'E',4:(IFDRational(121),IFDRational(0),IFDRational(0))}
        im.save(p,quality=90,exif=ex);photos.append(p)
    p=src/'透明.png';Image.new('RGBA',(96,64),(12,34,56,128)).save(p)
    if not ENGINE_ONLY:
        import pillow_heif
        pillow_heif.register_heif_opener()
        Image.new('RGB',(320,240),'orange').save(src/'IMG_HEIC.heic',format='HEIF')
    fixtures=Path(__file__).parent/'fixtures'
    for file in fixtures.glob('qa_clip.*'):shutil.copy2(file,src/file.name)
    all_files=scan_files(src,True); original=fingerprints(all_files)
    assert len(all_files)==(303 if ENGINE_ONLY else 304)
    m=read_metadata(photos[0]);assert (m.width,m.height,m.orientation)==(4032,3024,6) and m.capture_date.startswith('2024:02:29') and m.gps and abs(m.gps['latitude']-24.833333)<1e-5, m
    for p in photos:
        with Image.open(p) as im:im.load();assert im.format=='JPEG'
    assert read_metadata(src/'透明.png').width==96
    for ext in ('.mp4','.mov'):assert read_metadata(src/f'qa_clip{ext}').media_category=='video'
    if not ENGINE_ONLY:
        from main import image_preview,Viewer
        from PySide6.QtTest import QTest
        from video_thumbnail import VideoThumbnail
        for p in photos+[src/'透明.png',src/'IMG_HEIC.heic']:
            im=image_preview(p,192);assert not im.isNull() and max(im.width(),im.height())<=192,p
        assert read_metadata(src/'IMG_HEIC.heic').width==320
        thumb=image_preview(photos[0],192);assert thumb.height()>thumb.width(),'EXIF rotation not applied'
        viewer=Viewer([photos[0],photos[1]],0,None)
        try:
            viewer.showFullScreen();app.processEvents();assert viewer.isFullScreen() and not viewer.pix.isNull()
            viewer.film_toggle.setChecked(False);app.processEvents();assert not viewer.film.isVisible()
            viewer.film_toggle.setChecked(True);app.processEvents();assert viewer.film.isVisible()
            viewer.step(1);assert viewer.i==1 and not viewer.pix.isNull()
        finally:viewer.reject();app.processEvents()
        for ext in ('.mp4','.mov'):
            frames=[]; decoder=VideoThumbnail();assert decoder.request(src/f'qa_clip{ext}',frames.append)
            end=time.monotonic()+12
            while not frames and time.monotonic()<end:app.processEvents();QTest.qWait(20)
            assert len(frames)==1 and frames[0] is not None and not frames[0].isNull(),f'actual {ext} decoding failed'
        print('RC1 QA actual JPEG/PNG/HEIC preview, EXIF orientation, fullscreen filmstrip and MOV/MP4 decoded frames PASS',flush=True)
    with CatalogDatabase(root/'catalog.sqlite') as db:
        db.batch_update([photos[0]],rating=5,add_tags=['QA']); before=db.get_photo(photos[0]); assert before['rating']==5 and before['tags']
        pairs=plan_names(photos,[f'原地_{i:04d}' for i in range(300)])
        from qa_helpers import move_without_overwrite as move
        timed('real_jpeg_rename_300',lambda:execute(pairs,db,None if os.name=='nt' else move))
        assert db.get_photo(pairs[0][1])['rating']==5 and db.get_photo(pairs[0][1])['tags']==before['tags']
        for a,b in pairs:assert not a.exists() and a.parent==b.parent and compute_sha256(b)==original.pop(a);original[b]=compute_sha256(b)
    organizer=RecoverableOrganizer(SafeFileEngine(root/'state'))
    renamed=[b for a,b in pairs]
    plan=preview_organize(renamed,dst,lambda p,i,date:f'2024/旅行/{p.name}',native=True)
    log,rows=timed('real_jpeg_organize_300',lambda:organizer.execute(plan));assert len(rows)==300
    assert all(not r.source.exists() and compute_sha256(r.dest)==original[r.source] for r in plan)
    assert len(timed('real_jpeg_undo_300',lambda:organizer.undo(log)))==300
    assert fingerprints(original)==original
    manager=ImportExportManager(imported,SafeFileEngine(root/'import_state'),lambda p,i,date:p.name)
    plan=manager.preview_import(list(original));results=timed('real_media_import',lambda:manager.execute_import(plan))
    assert len(results)==len(original) and Counter(compute_sha256(r.dest) for r in plan)==Counter(original.values())
    first=timed('real_media_backup',lambda:backup(src,saved));assert first.copied==len(original) and not first.errors and not first.stopped
    second=timed('real_media_backup_repeat',lambda:backup(src,saved));assert second.copied==0 and second.identical==len(original) and not second.errors
    assert all(compute_sha256(saved/p.relative_to(src))==h for p,h in original.items()) and fingerprints(original)==original
    print(f'RC1 QA encoded media workflow PASS count={len(original)} bytes={sum(p.stat().st_size for p in original)}; generated fixtures, not real phone photos',flush=True)

def native_recycle(root):
    from recycle_backend import recycle_only
    for n in (100,1000,10000):
        src=root/f'isolated_recycle_{n}';src.mkdir();paths=[src/f'qa_{i:05d}.jpg' for i in range(n)]
        for p in paths:p.write_bytes(b'generated QA only')
        moved,errors=timed(f'Windows_native_recycle_{n}',lambda:recycle_files(paths,recycle_only))
        assert not errors and moved==paths and not any(src.iterdir()),(len(moved),errors[:5])
        print(f'RC1 QA Windows actual recycle {n} PASS (QFile.moveToTrash, no fallback)',flush=True)

if __name__=='__main__':
    if not ENGINE_ONLY and os.name!='nt':raise RuntimeError('Full independent gate requires Windows')
    app=None
    if not ENGINE_ONLY:
        from PySide6.QtWidgets import QApplication
        app=QApplication([])
    with tempfile.TemporaryDirectory(prefix='prismora_rc1_qa_') as d:
        root=Path(d).resolve();actual_media(root,app)
        if not ENGINE_ONLY:native_recycle(root)
    print('RC1 QA engine-only PASS; Windows codec/GUI/native recycle NOT TESTED' if ENGINE_ONLY else 'RC1 QA full automated Windows gate PASS; physical devices and independent human review NOT TESTED',flush=True)
