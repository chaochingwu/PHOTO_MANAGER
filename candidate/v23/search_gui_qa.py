"""Windows/Qt synthetic end-to-end gate, no real photo library."""
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog
from workflow_gui_qa import wait_for


def verify_search(w,app,d):
    root=Path(d)/'catalog-search-qa';root.mkdir();a=root/'a';b=root/'b';a.mkdir();b.mkdir()
    p=a/'01.jpg';q=a/'02.jpg';r=b/'03.jpg'
    for x in (p,q,r):Image.new('RGB',(32,24),'orange').save(x)
    before={x:x.read_bytes() for x in (p,q,r)}
    def names():return {Path(w.gallery.item(i).data(Qt.ItemDataRole.UserRole)) for i in range(w.gallery.count())}
    w.search.clear();w.open_folder(a);wait_for(lambda:names()=={p,q},'search fixture folder not loaded')
    w.gallery.item(0).setSelected(True)
    with patch.object(QInputDialog,'getText',return_value=('美女，旅行',True)):
        w.commands['加入 TAG'].trigger()
    assert '美女' in w.db.get_photo(p)['tags']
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
    assert all(x.read_bytes()==v for x,v in before.items())
    print('GUI Chinese TAG write, local and global search, zero results, scope and original bytes PASS',flush=True)
