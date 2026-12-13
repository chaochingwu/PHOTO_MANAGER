"""GUI release gate: test actual rendered control geometry and scrolling, save evidence."""
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PIL import Image, ImageDraw
from pathlib import Path
import tempfile
from PySide6.QtGui import QFontMetrics

def verify_chrome(w, app, output):
    output.mkdir(parents=True,exist_ok=True)
    w.timer.stop(); w.pool.waitForDone(); w.drain_results(); app.processEvents()
    w.generation+=1
    for width,height in [(1024,768),(1400,850)]:
        w.resize(width,height); app.processEvents(); QTest.qWait(100)
        for b in w.window_buttons:
            assert b.isVisible() and b.isEnabled() and not b.icon().isNull(), b.toolTip()
            assert w.rect().contains(b.mapTo(w,QPoint(0,0))) and w.rect().contains(b.mapTo(w,b.rect().bottomRight())), b.toolTip()
        assert w.window_buttons[-1].mapTo(w,QPoint(0,0)).x() > w.width()-60
        assert w.title_logo.isVisible()
    # Actual gallery with overflowing content; no filesystem operations.
    w.gallery.blockSignals(True);w.gallery.clear()
    with tempfile.TemporaryDirectory() as temp:
        for i in range(150):
            p=Path(temp)/f'QA_{i:04}.JPG'
            im=Image.new('RGB',(160,100),(80+i%100,120,160)); ImageDraw.Draw(im).rectangle((20,20,90,80),fill=(220,180,90)); im.save(p)
            from PySide6.QtWidgets import QListWidgetItem
            from PySide6.QtGui import QIcon, QPixmap
            pix=w.cached_thumbnail(p,96); assert not pix.isNull()
            w.gallery.addItem(QListWidgetItem(QIcon(QPixmap.fromImage(pix)),p.name))
    print('Effective font:',app.font().family(), 'missing:',[c for c in '檔案編輯檢視匯入批次分類同步工具說明關閉照片資料夾' if not QFontMetrics(app.font()).inFontUcs4(ord(c))],flush=True)
    assert all(QFontMetrics(app.font()).inFontUcs4(ord(c)) for c in '檔案編輯檢視匯入批次分類同步工具說明關閉照片資料夾'), 'CJK glyph coverage failed'
    assert w.gallery.gridSize().height() <= w.gallery.iconSize().height()+30
    print('Font:',app.font().family(), 'CJK coverage:', all(QFontMetrics(app.font()).inFontUcs4(ord(c)) for c in '檔案編輯檢視關閉'),flush=True)
    w.gallery.doItemsLayout();app.processEvents();QTest.qWait(100)
    bar=w.gallery.verticalScrollBar()
    assert bar.isVisible() and bar.maximum()>bar.minimum() and bar.width()>=10
    bar.setValue(bar.maximum());assert bar.value()==bar.maximum();bar.setValue(0)
    assert w.tree.verticalScrollBar().isVisible()
    for name in ('up','down','left','right'):
        from ui_theme import ASSETS
        from PySide6.QtGui import QIcon, QPixmap
        assert not QIcon(str(ASSETS/(name+'.svg'))).pixmap(8,8).isNull(), name
    assert w.grab().save(str(output/'R08_main_1400.png'))
    # Check maximize/restore control through real click.
    QTest.mouseClick(w.window_buttons[1],Qt.MouseButton.LeftButton);app.processEvents();assert w.isMaximized()
    QTest.mouseClick(w.window_buttons[1],Qt.MouseButton.LeftButton);app.processEvents();assert not w.isMaximized()
    w.gallery.clear();w.gallery.blockSignals(False);w.timer.start(100)
    print('R08 GUI chrome: visible controls, overflow scroll, SVG resources, maximize/restore PASS',flush=True)
