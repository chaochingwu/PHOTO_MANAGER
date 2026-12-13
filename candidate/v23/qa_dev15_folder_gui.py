import tempfile,time
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication,QMessageBox,QInputDialog
from main import Browser
app=QApplication([])
w=Browser()
w.show()
def wait():
    end=time.monotonic()+30
    while w.busy and time.monotonic()<end:
        app.processEvents()
        time.sleep(.01)
    assert not w.busy
    app.processEvents()
with tempfile.TemporaryDirectory(prefix='prismora_dev15_') as tmp:
    root=Path(tmp).resolve()
    src=root/'source';src.mkdir()
    dest=root/'destination';dest.mkdir()
    photo=src/'photo.jpg';photo.write_bytes(b'qa only')
    pid=w.db.register_photo(photo,rating=4,favorite=True,tags=['qa'])
    menu=w.make_folder_context_menu(src)
    actions={a.text():a for a in menu.actions()}
    assert '剪下' in actions and '重新命名…' in actions
    assert '加入常用資料夾' in actions
    from common_folders import list_folders,open_folder
    actions['加入常用資料夾'].trigger()
    assert list_folders(w.db)==[str(src)]
    with patch.object(QInputDialog,'getItem',return_value=(str(src),True)):
        actions['常用資料夾…'].trigger()
    assert w.folder==src
    actions['剪下'].trigger()
    assert w.folder_clipboard_source()==src
    from PySide6.QtCore import QMimeData,QUrl
    mime=QMimeData();mime.setUrls([QUrl.fromLocalFile(str(src))])
    mime.setData('application/x-photo-manager-folder-cut',b'forged')
    QApplication.clipboard().setMimeData(mime)
    assert w.folder_clipboard_source() is None
    actions['剪下'].trigger()
    assert w.folder_clipboard_source()==src
    stale=root/'stale';stale.mkdir()
    w.copy_tree_folder(stale,cut=True)
    stale.rmdir();stale.write_bytes(b'replacement')
    assert w.folder_clipboard_source() is None
    errors=[]
    with patch.object(w,'error',side_effect=errors.append):
        w.paste_tree_folder(dest)
    assert errors and stale.read_bytes()==b'replacement'
    actions['剪下'].trigger()
    assert w.folder_clipboard_source()==src
    menu.deleteLater()
    with patch.object(QMessageBox,'question',return_value=QMessageBox.StandardButton.Yes),patch.object(w,'error',side_effect=AssertionError):
        w.paste_tree_folder(dest)
        wait()
        moved=dest/'source'
        assert moved.is_dir() and not src.exists()
        assert w.db.get_photo(moved/'photo.jpg')['photo_id']==pid
        assert w.folder_clipboard_source() is None
        with patch.object(QInputDialog,'getText',return_value=('renamed',True)):
            w.rename_tree_folder(moved)
            wait()
        final=dest/'renamed'/'photo.jpg'
        assert final.read_bytes()==b'qa only'
        record=w.db.get_photo(final)
        assert record['photo_id']==pid and record['rating']==4 and record['favorite'] and 'qa' in record['tags']
        assert list_folders(w.db)==[str(final.parent)]
        assert open_folder(w.db,final.parent)==final.parent
        with patch.object(QInputDialog,'getItem',return_value=(str(final.parent),True)):
            w.choose_common_folder(remove=True)
        assert not list_folders(w.db) and final.exists()
        unindexed=root/'recycle-me';unindexed.mkdir()
        (unindexed/'qa-only.jpg').write_bytes(b'generated QA')
        recycle_menu=w.make_folder_context_menu(unindexed)
        try:
            action=next(a for a in recycle_menu.actions() if a.text()=='移至資源回收筒…')
            action.trigger();wait()
            assert not unindexed.exists()
        finally:recycle_menu.deleteLater()
        assert final.exists() and w.db.get_photo(final)['photo_id']==pid
        # GUI round trip with simulated shell restore by same-volume
        # rename, plus actual native recycle in independent core gate.
        from indexed_folder_recycle import list_archives
        from common_folders import add_folder
        indexed=final.parent
        add_folder(w.db,indexed)
        staged=root/'staged-shell-restore'
        with patch('folder_recycle.recycle_only',side_effect=lambda p:Path(p).rename(staged)):
            w.recycle_tree_folder(indexed);wait()
        assert not indexed.exists() and staged.is_dir()
        assert w.db.get_photo(final) is None
        row=next(r for r in list_archives(w.db) if r['source']==str(indexed))
        assert row['state']=='RECYCLED'
        staged.rename(indexed)
        label=row['source']+' | '+row['state']+' | '+row['token']
        with patch.object(QInputDialog,'getItem',return_value=(label,True)):
            w.restore_folder_index();wait()
        record=w.db.get_photo(final)
        assert record['photo_id']==pid and record['rating']==4 and record['favorite'] and 'qa' in record['tags']
        assert list_folders(w.db)==[str(indexed)]
        assert not any(r['token']==row['token'] for r in list_archives(w.db))
        print('DEV22 indexed recycle / restore GUI simulated shell round trip PASS',flush=True)
    print('DEV15 actual folder menu cut paste rename and catalog PASS',flush=True)
    w.close()
