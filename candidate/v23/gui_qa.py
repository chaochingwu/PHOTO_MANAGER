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


def verify_dialog_chrome(w, app):
    """Native DWM readback; actual Windows rendering remains a visual gate."""
    import sys
    if sys.platform != 'win32' or sys.getwindowsversion().build < 22000:
        print('Dialog caption Windows 11 gate not applicable', flush=True)
        return
    from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox
    from PySide6.QtCore import QTimer
    from dialog_chrome import read_caption, CAPTION_COLOR, TEXT_COLOR, CAPTION, TEXT
    def check(d):
        for attr, expected in ((CAPTION_COLOR, CAPTION), (TEXT_COLOR, TEXT)):
            hr, value = read_caption(int(d.winId()), attr)
            assert hr == 0 and value == expected, (type(d).__name__, attr, hr, value)
    for d in (QDialog(w), QMessageBox(w), QInputDialog(w), QMessageBox()):
        d.setWindowTitle('PRISMORA dialog QA')
        try:
            d.show(); app.processEvents(); check(d)
        finally:
            d.close()
    # Exercise the actual static getText path used by rename. Always dismiss.
    errors = []
    def inspect_modal():
        d = app.activeModalWidget()
        if not isinstance(d, QInputDialog):
            errors.append('Rename dialog not found')
            # A subsequent timer can reject the input if still opening.
            for widget in app.topLevelWidgets():
                if isinstance(widget, QInputDialog) and widget.isVisible():
                    widget.reject()
            return
        try:
            check(d)
        except Exception as exc:
            errors.append(str(exc))
        finally:
            d.reject()
    QTimer.singleShot(150, inspect_modal)
    QTimer.singleShot(3000, lambda: [d.reject() for d in app.topLevelWidgets() if isinstance(d, QInputDialog) and d.isVisible() and d.windowTitle()=='PRISMORA rename QA'])
    _, ok = QInputDialog.getText(w, 'PRISMORA rename QA', 'New name')
    assert not ok and not errors, errors
    print('Windows DWM dialog caption readback PASS', flush=True)


def verify_window_placement(w, app):
    """Real Qt event dispatch with a forced native-move failure; no fake screen."""
    from unittest.mock import patch
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QCursor, QMouseEvent
    w.recenter_window(); app.processEvents()
    assert not w.isMaximized() and not w.isFullScreen()
    area=w._screen_work_area(QCursor.pos())
    assert area is not None
    assert w.geometry().x() >= area[0] and w.geometry().y() >= area[1]
    widget=w.title_logo
    local=QPoint(12,12); start=widget.mapToGlobal(local)
    def dispatch(kind, pos, button, buttons):
        event=QMouseEvent(kind,QPointF(widget.mapFromGlobal(pos)),QPointF(pos),button,buttons,Qt.KeyboardModifier.NoModifier)
        app.sendEvent(widget,event)
    before=w.geometry()
    # Small displays may have no room to move, so assert exact clamped geometry.
    from window_placement import drag_window
    left=Qt.MouseButton.LeftButton; none=Qt.MouseButton.NoButton
    with patch.object(w,'_start_title_move',return_value=False):
        dispatch(QEvent.Type.MouseButtonPress,start,left,left)
        state=w._title_drag_state
        assert state is not None
        target=start+QPoint(75,50)
        expected=drag_window(w._screen_work_area(target),(target.x(),target.y()),state[1],state[2],w._window_minimum())
        dispatch(QEvent.Type.MouseMove,target,none,left)
        assert w.geometry().getRect()==expected,(w.geometry().getRect(),expected)
        dispatch(QEvent.Type.MouseButtonRelease,target,left,none)
        assert w._title_drag_state is None
    assert w.commands['重置視窗位置'].shortcut().toString()=='Ctrl+Shift+Home'
    w.commands['重置視窗位置'].trigger();app.processEvents()
    assert not w.isMaximized()
    print('Window placement and forced native-drag fallback PASS (actual Qt; multi-monitor requires hardware)',flush=True)
