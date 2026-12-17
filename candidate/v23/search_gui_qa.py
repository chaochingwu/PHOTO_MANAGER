"""Windows/Qt synthetic end-to-end gate, no real photo library."""
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialogButtonBox, QMessageBox
from tag_editor_dialog import TagEditorDialog
from catalog_search import split_tags
from workflow_gui_qa import wait_for


def verify_search(w,app,d):
    root=Path(d).resolve()/'catalog-search-qa';root.mkdir();a=root/'a';b=root/'b';a.mkdir();b.mkdir()
    p=a/'01.jpg';q=a/'02.jpg';r=b/'03.jpg'
    for x in (p,q,r):Image.new('RGB',(32,24),'orange').save(x)
    before={x:x.read_bytes() for x in (p,q,r)}
    def item_path(item):return Path(item.data(Qt.ItemDataRole.UserRole)).resolve()
    def names():return {item_path(w.gallery.item(i)) for i in range(w.gallery.count())}
    def select(paths):
        w.gallery.clearSelection()
        for i in range(w.gallery.count()):
            item=w.gallery.item(i);item.setSelected(item_path(item) in paths)
        assert {x.resolve() for x in w.selected()}==set(paths)
    def edit(value, mode, existing=None, replace=False):
        errors=[];driven=[]
        def drive():
            dialog=app.activeModalWidget()
            try:
                assert isinstance(dialog,TagEditorDialog),type(dialog).__name__
                assert dialog.mode()==mode,(dialog.mode(),mode)
                assert '帥哥,我兒子' in dialog.hint.text() and '半形逗號' in dialog.hint.text()
                if existing is not None:assert set(split_tags(dialog.tags_edit.text()))==set(existing)
                if replace:
                    dialog.replace_radio.click();assert dialog.mode()==dialog.REPLACE
                dialog.tags_edit.setText(value)
                driven.append(True)
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
            except BaseException as exc:
                errors.append(exc)
                if isinstance(dialog,TagEditorDialog):dialog.reject()
        watchdog=QTimer();watchdog.setSingleShot(True)
        def timeout():
            errors.append('TAG editor timeout')
            for widget in app.topLevelWidgets():
                if isinstance(widget,TagEditorDialog) and widget.isVisible():widget.reject()
        watchdog.timeout.connect(timeout);watchdog.start(5000)
        QTimer.singleShot(100,drive)
        try:w.commands['編輯 TAG…'].trigger()
        finally:watchdog.stop()
        assert driven and not errors,errors
    w.search.clear();w.open_folder(a);wait_for(lambda:names()=={p,q},'search fixture folder not loaded')
    select({p});edit('美女，旅行',TagEditorDialog.REPLACE,[])
    assert set(w.db.get_photo(p)['tags'])=={'美女','旅行'}
    w.db.batch_update([r],add_tags=['美女'])
    w.search.setText('美女');assert names()=={p},names()
    w.search.setText('不存在');assert not names()
    w.search.setText(' 美女 ');assert names()=={p}
    w.catalog_button.click();wait_for(lambda:names()=={p,r},'global TAG search missing cross-folder records')
    w.search.setText('旅行');wait_for(lambda:names()=={p},'global TAG query not refreshed')
    w.search.setText('不存在');wait_for(lambda:'無符合結果' in w.count.text(),'global no-result status absent')
    assert not names()
    w.search.setText('美女');wait_for(lambda:names()=={p,r},'global TAG re-search failed')
    w.catalog_button.click();wait_for(lambda:names()=={p},'return to folder scope failed')
    w.search.clear();assert names()=={p,q}
    select({p});edit('帥哥,我兒子',TagEditorDialog.REPLACE,['美女','旅行'])
    assert set(w.db.get_photo(p)['tags'])=={'帥哥','我兒子'}
    w.search.setText('美女');assert not names()
    w.search.setText('我兒子');assert names()=={p}
    w.search.clear();select({p,q});edit('家庭',TagEditorDialog.APPEND,[])
    assert set(w.db.get_photo(p)['tags'])=={'帥哥','我兒子','家庭'}
    assert w.db.get_photo(q)['tags']==['家庭']
    select({p,q});edit('家庭旅遊',TagEditorDialog.APPEND,[],replace=True)
    assert all(w.db.get_photo(x)['tags']==['家庭旅遊'] for x in (p,q))
    select({p})
    with patch.object(QMessageBox,'question',return_value=QMessageBox.StandardButton.No) as confirm:
        edit('',TagEditorDialog.REPLACE,['家庭旅遊']);assert confirm.call_count==1
    assert w.db.get_photo(p)['tags']==['家庭旅遊']
    select({p})
    with patch.object(QMessageBox,'question',return_value=QMessageBox.StandardButton.Yes) as confirm:
        edit('',TagEditorDialog.REPLACE,['家庭旅遊']);assert confirm.call_count==1
    assert w.db.get_photo(p)['tags']==[] and w.db.get_photo(q)['tags']==['家庭旅遊']
    assert w.db.get_photo(r)['tags']==['美女']
    assert all(x.read_bytes()==v for x,v in before.items())
    print('GUI Chinese TAG edit, append/replace/clear, local/global search, scope and original bytes PASS',flush=True)
