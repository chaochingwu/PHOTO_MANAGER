"""Packaged Windows integration case: no real photos, no global app state."""
import os
import time
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import Qt, QThread
from PySide6.QtGui import QIcon, QPixmap

def verify_batch_rename(w, app, directory, module):
    was_active=w.timer.isActive()
    try:return _verify_batch_rename(w, app, directory, module)
    finally:
        if was_active:w.timer.start()
        else:w.timer.stop()

def _verify_batch_rename(w, app, directory, module):
    # Browser construction may already have started its normal startup scan.
    w.timer.stop()
    assert w.pool.waitForDone(15000);assert w.media_pool.waitForDone(15000)
    w.drain_results(); app.processEvents()
    root=Path(directory)/'rename-qa'
    root.mkdir()
    sources=[root/f'original_{i:03d}.jpg' for i in range(300)]
    for p in sources:p.write_bytes(p.name.encode())
    w.paths=sources
    w.folder=root
    w.ext_filter=None
    w.filter_mode='all';w.sort_mode='name';w.search.clear()
    from batch_rename_dialog import BatchRenameDialog
    dialog=BatchRenameDialog(w,sources)
    dialog.template.setText('Test_%N_*');dialog.start.setValue(7);dialog.digits.setValue(4)
    assert dialog.table.rowCount()==50
    assert dialog.table.item(0,1).text()=='Test_0007_original_000.jpg'
    dialog.reject();dialog.deleteLater()
    pix=QPixmap(4,4)
    pix.fill(Qt.GlobalColor.blue)
    icon=QIcon(pix)
    w.thumbs={str(p):icon for p in sources}
    w.populate()
    cached_before=set(w.thumbs)
    assert len(cached_before)==w.gallery.THUMB_LIMIT
    assert set(w.gallery.thumbnail_refs)==cached_before
    w.gallery.blockSignals(True)
    w.gallery.selectAll()
    w.gallery.blockSignals(False)
    w.db.batch_update([sources[0]],favorite=True,rating=5,add_tags=['rename-qa'])
    real_plan=module['plan_names']
    real_execute=module['execute_rename']
    def checked_plan(*args):
        assert QThread.currentThread()!=app.thread(), 'Plan ran on GUI thread'
        return real_plan(*args)
    def checked_execute(pairs,db):
        assert QThread.currentThread()!=app.thread(), 'Commit ran on GUI thread'
        if os.name=='nt':return real_execute(pairs,db)
        def guarded_move(a,b):
            if b.exists():raise FileExistsError(b)
            a.rename(b)
        return real_execute(pairs,db,guarded_move)
    def wait():
        end=time.monotonic()+20
        ticks=0
        while w.busy and time.monotonic()<end:
            app.processEvents()
            time.sleep(.005)
            ticks+=1
        assert ticks>0, 'Qt event loop could not tick'
        assert not w.busy, '300-file rename did not finish'
    def unexpected(*args,**kwargs):
        raise AssertionError('Rename attempted a folder rescan or media read')
    errors=[]
    with patch.dict(module,{'plan_names':checked_plan,'execute_rename':checked_execute,'image_preview':unexpected,'read_metadata':unexpected}), patch.object(w,'open_folder',side_effect=unexpected), patch.object(w,'error',side_effect=errors.append):
        with patch.object(w,'preview',return_value=False):
            w.apply_rename(sources,[f'canceled_{i:03d}' for i in range(300)])
            wait()
        assert all(p.exists() for p in sources), 'Preview cancel changed original names'
        start=time.monotonic()
        with patch.object(w,'preview',return_value=True), patch.object(w,'populate',side_effect=unexpected):
            w.apply_rename(sources,[f'renamed_{i:03d}' for i in range(300)])
            wait()
        elapsed=time.monotonic()-start
    expected=[root/f'renamed_{i:03d}.jpg' for i in range(300)]
    assert not errors, errors
    assert not any(p.exists() for p in sources)
    assert all(b.read_bytes()==a.name.encode() for a,b in zip(sources,expected))
    assert len(list(root.iterdir()))==300
    assert w.paths==expected and set(w.selected())==set(expected)
    retained={str(b) for a,b in zip(sources,expected) if str(a) in cached_before}
    assert set(w.thumbs)==retained and set(w.gallery.thumbnail_refs)==retained
    assert all(w.thumbs[p].cacheKey()==icon.cacheKey() for p in retained)
    for i in range(w.gallery.count()):
        item=w.gallery.item(i);key=item.data(Qt.ItemDataRole.UserRole)
        assert (not item.icon().isNull())==(key in retained)
        if key in retained:assert item.icon().cacheKey()==icon.cacheKey()
    # Rebuild under the same paths without a rescan or decode.
    w.populate()
    assert set(w.thumbs)==retained and set(w.gallery.thumbnail_refs)==retained
    assert all(w.thumbs[p].cacheKey()==icon.cacheKey() for p in retained)
    rec=w.db.get_photo(expected[0])
    assert rec['favorite'] and rec['rating']==5 and rec['tags']==['rename-qa']
    print(f'R13 rename QA: 300 UI paths, cancel, no rescan or content read, metadata, worker threads PASS ({elapsed:.3f}s with test UI)',flush=True)
