"""Synthetic GUI release gate; never uses user files."""
import os,time
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import Qt,QThread
from PySide6.QtGui import QIcon,QPixmap

def verify_delete(w,app,d,module):
    was_active=w.timer.isActive()
    try:return _verify_delete(w,app,d,module)
    finally:
        if was_active:w.timer.start()
        else:w.timer.stop()

def _verify_delete(w,app,d,module):
    root=Path(d)/'delete-qa';root.mkdir();timer_was_active=w.timer.isActive();w.timer.stop();w.selection_timer.stop()
    assert w.pool.waitForDone(15000);assert w.media_pool.waitForDone(15000);w.drain_results();app.processEvents()
    a,b=[root/f'{x}.jpg' for x in ('a','b')]
    for p in (a,b):p.write_bytes(b'synthetic')
    w.paths=[a,b];w.folder=root;w.ext_filter=None;w.thumbs={}
    pix=QPixmap(4,4);pix.fill(Qt.GlobalColor.gray);icon=QIcon(pix);w.thumbs={str(a):icon,str(b):icon}
    w.gallery.blockSignals(True);w.populate();w.gallery.setCurrentRow(0);w.gallery.blockSignals(False)
    w.selection_timer.stop();errors=[]
    def no_scan(*args,**kwargs):raise AssertionError('Delete attempted full folder scan')
    def wait():
        until=time.monotonic()+20
        while w.busy and time.monotonic()<until:app.processEvents();time.sleep(.005)
        assert not w.busy,'Delete timed out'
    def fake_trash(path):
        assert QThread.currentThread()!=app.thread(),'Recycle ran on GUI thread'
        # Emulate recycle using a separate temporary folder, not permanent deletion.
        moved=root/'recycled';moved.mkdir(exist_ok=True);Path(path).rename(moved/Path(path).name)
    with patch.object(w,'open_folder',side_effect=no_scan),patch.object(w,'error',side_effect=errors.append),patch.object(w,'selection_changed',return_value=None):
        from threading import Event
        started,release=Event(),Event()
        def reader():
            started.set();assert release.wait(10),'QA reader release timeout';return None
        w.work(reader,lambda _:None,pool=w.media_pool)
        assert started.wait(3),'QA reader did not start'
        try:
            w._delete_paths([a],fake_trash)
            app.processEvents();time.sleep(.05);app.processEvents()
            assert w.busy and a.exists(),'Recycled before current media reader finished'
        finally:release.set()
        wait()
        assert not a.exists() and b.exists();assert w.paths==[b] and w.gallery.count()==1
        assert w.thumbs[str(b)].cacheKey()==icon.cacheKey();assert str(a) not in w.thumbs
        def fail(_):raise OSError('synthetic locked file')
        w._delete_paths([b],fail);wait();assert b.exists() and w.paths==[b] and len(errors)==1
        w._delete_paths([b],fake_trash);wait();assert w.gallery.count()==0 and w.paths==[]
        # Exercise dedup with a live reader and a synthetic recycle destination.
        from auto_dedup import plan_duplicates
        from PySide6.QtWidgets import QMessageBox
        keeper=root/'dedup-keeper.jpg';candidate=root/'dedup-copy.jpg'
        # Deterministic keeper selection uses lexical order.
        keeper,candidate=sorted((keeper,candidate))
        for p in (keeper,candidate):p.write_bytes(b'dedup synthetic')
        w.paths=[keeper,candidate];w.populate();w.selection_timer.stop()
        plan=plan_duplicates([keeper,candidate],root)
        started,release=Event(),Event()
        w.work(reader,lambda _:None,pool=w.media_pool)
        assert started.wait(3),'Dedup QA reader did not start'
        with patch.object(QMessageBox,'information',return_value=QMessageBox.StandardButton.Ok):
            try:
                w._execute_duplicate_plan(plan,fake_trash)
                app.processEvents();time.sleep(.05);app.processEvents()
                assert w.busy and candidate.exists(),'Dedup recycled before media reader finished'
            finally:release.set()
            wait()
        assert keeper.exists(), 'Dedup keeper missing'
        assert not candidate.exists(), ('Dedup candidate not recycled', errors)
        assert w.paths==[keeper], ('Dedup stale display paths', w.paths, keeper, errors)
        assert w.gallery.count()==1, ('Dedup stale gallery rows', w.gallery.count())
        from organize import RECOVERY
        recoveries=list((root/RECOVERY).glob('*/'+candidate.name))
        assert len(recoveries)==1, ('Dedup candidate missing from PRISMORA recoverable area', recoveries, errors)
        assert recoveries[0].read_bytes()==keeper.read_bytes()
        logs=w.duplicates.recent()
        assert logs, 'Dedup operation history was not written'
        assert w.duplicates.undo(logs[0],db=w.db)==1, 'Dedup Undo did not restore candidate'
        assert candidate.read_bytes()==keeper.read_bytes()
        w.paths=[keeper,candidate];w.populate();w.selection_timer.stop()
        assert w.gallery.count()==2
        assert len(errors)==1,errors
        # Actual Windows native recycle test with generated file only.
        if os.name=='nt':
            from recycle_backend import recycle_only
            p=root/'native-recycle-test.jpg';p.write_bytes(b'synthetic')
            w.paths=[p];w.populate();w.selection_timer.stop();w._delete_paths([p],recycle_only);wait()
            assert not p.exists() and not w.paths and len(errors)==1,errors
    if timer_was_active:w.timer.start()
    assert w.timer.isActive()==timer_was_active,'Delete fixture did not restore media timer'
    print('R14 delete QA: single/last/failure, cache, no rescan, GUI event loop; native recycle on Windows PASS',flush=True)
