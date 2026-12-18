"""Real Qt dispatch and worker completion; isolated synthetic files only."""
from pathlib import Path
from threading import Event
import time
from unittest.mock import patch
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox, QProgressBar, QPushButton
from PySide6.QtCore import QThread
from privacy_lock import PrivacyLockManager


def wait_for(predicate, message, timeout=20):
    deadline=time.monotonic()+timeout
    while not predicate() and time.monotonic()<deadline:
        QTest.qWait(15)
    assert predicate(), message


def verify_thumbnail_shortcuts(w, app):
    """Test actual Browser QAction dispatch, not merely triggering an action."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence
    ctrl=Qt.KeyboardModifier.ControlModifier
    shift=Qt.KeyboardModifier.ShiftModifier
    expected={'Ctrl+=','Ctrl++','Ctrl+Shift+=','Ctrl+Shift++'}
    actual={seq.toString(QKeySequence.SequenceFormat.PortableText) for seq in w.commands['縮圖放大'].shortcuts()}
    assert expected <= actual, (expected,actual)
    w.activateWindow();w.gallery.setFocus();app.processEvents()
    previous=w.slider.value()
    try:
        for key,mod in ((Qt.Key.Key_Equal,ctrl),(Qt.Key.Key_Plus,ctrl),(Qt.Key.Key_Equal,ctrl|shift),(Qt.Key.Key_Plus,ctrl|shift)):
            w.slider.setValue(128)
            QTest.keyClick(w.gallery,key,mod)
            QTest.qWait(30)
            assert w.slider.value()==144,(key,mod,w.slider.value())
            QTest.keyClick(w.gallery,Qt.Key.Key_Minus,ctrl)
            QTest.qWait(30)
            assert w.slider.value()==128
        w.slider.setValue(w.slider.maximum())
        QTest.keyClick(w.gallery,Qt.Key.Key_Equal,ctrl);QTest.qWait(30)
        assert w.slider.value()==w.slider.maximum()
        w.slider.setValue(w.slider.minimum())
        QTest.keyClick(w.gallery,Qt.Key.Key_Minus,ctrl);QTest.qWait(30)
        assert w.slider.value()==w.slider.minimum()
    finally:
        w.slider.setValue(previous)
    print('GUI thumbnail shortcut aliases, single step, inverse and limits PASS',flush=True)


def verify_archive_dialog(w, app, directory):
    """Drive the actual combined dialog, using synthetic paths only; no file mutation."""
    from PySide6.QtCore import QTimer
    import os
    from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLineEdit, QComboBox, QSpinBox, QTableWidget, QCheckBox, QScrollArea
    root=Path(directory)/'archive-dialog-qa';root.mkdir();dst=root/'library';dst.mkdir()
    p=root/'IMG_0001.jpg';p.write_bytes(b'photo');shot=root/'Screenshot_2026-12-18.PNG';shot.write_bytes(b'shot');errors=[];plans=[]
    def drive():
        d=app.activeModalWidget()
        try:
            assert isinstance(d,QDialog) and d.objectName()=='archiveNamingDialog'
            op=d.findChild(QComboBox,'archiveOperation');assert op.currentIndex()==0
            d.findChild(QLineEdit,'archiveDestination').setText(str(dst))
            d.findChild(QLineEdit,'archiveTemplate').setText('%D_旅行_%N')
            d.findChild(QLineEdit,'archiveDate').setText('2025-08-16')
            d.findChild(QSpinBox,'archiveStart').setValue(9)
            d.findChild(QSpinBox,'archiveDigits').setValue(4)
            d.findChild(QComboBox,'archiveLayout').setCurrentIndex(3)
            assert d.findChild(QTableWidget,'archiveLivePreview').item(0,1).text().replace('\\','/')=='2025/08/2025-08-16_旅行_0009.jpg'
            route=d.findChild(QCheckBox,'archiveScreenshotRoute');assert not route.isChecked()
            names=d.findChild(QComboBox,'archiveScreenshotName');assert names.currentIndex()==0
            scroll=d.findChild(QScrollArea);assert scroll.verticalScrollBar().value()==0
            assert scroll.viewport().rect().contains(route.mapTo(scroll.viewport(),route.rect().center())), 'Screenshot option must be visible without scrolling'
            assert scroll.viewport().rect().contains(names.mapTo(scroll.viewport(),names.rect().center())), 'Screenshot naming must be visible without scrolling'
            route.setChecked(True);names.setCurrentIndex(1)
            live=d.findChild(QTableWidget,'archiveLivePreview')
            assert live.item(1,1).text().replace('\\','/')=='SCREENSHOTS/2025/08/截圖_2025-08-16_0009.PNG'
            names.setCurrentIndex(2)
            assert live.item(1,1).text().replace('\\','/')=='SCREENSHOTS/2025/08/截圖_2025_0009.PNG'
            assert '截圖' in live.item(1,2).text()
            if os.environ.get('PM_QA_OUTPUT'):
                app.processEvents()
                assert d.grab().save(str(Path(os.environ['PM_QA_OUTPUT'])/'archive_screenshot.png'))
            op.setCurrentIndex(1)
            d.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        except BaseException as exc:
            errors.append(exc)
            if isinstance(d,QDialog):d.reject()
    with patch.object(w,'selected',return_value=[p,shot]), patch.object(w,'choose_organize_paths',return_value=[p,shot]), patch.object(w,'organize_plan',side_effect=lambda *args: plans.append(args)):
        QTimer.singleShot(100,drive)
        w.commands['批次改名與歸檔…'].trigger()
    assert not errors,errors
    assert len(plans)==1,plans
    paths,target,namer,in_place=plans[0]
    assert paths==(p,shot) and target==dst and not in_place and namer(p,0,None).replace('\\','/')=='2025/08/2025-08-16_旅行_0009.jpg'
    assert namer(shot,1,None).replace('\\','/')=='SCREENSHOTS/2025/08/截圖_2025_0009.PNG'
    assert p.read_bytes()==b'photo' and shot.read_bytes()==b'shot' and not list(dst.iterdir())
    print('GUI combined archive dialog: actual controls, preview, safe mode and plan only PASS',flush=True)


def verify_workflow(w, app, directory):
    root=Path(directory)/'workflow-gui-qa';root.mkdir()
    src=root/'來源';dst=root/'目的';src.mkdir();dst.mkdir()
    (src/'子目錄').mkdir();(src/'空資料夾').mkdir()
    original=src/'子目錄'/'文件.txt';original.write_bytes(b'first')
    (dst/'保留.txt').write_bytes(b'extra')
    yes=QMessageBox.StandardButton.Yes;no=QMessageBox.StandardButton.No
    results=[];errors=[]
    def backup_command(answer):
        with patch.object(QFileDialog,'getExistingDirectory',side_effect=[str(src),str(dst)]), \
             patch.object(QMessageBox,'question',return_value=answer), \
             patch.object(QMessageBox,'information',side_effect=lambda parent,title,message:results.append(message)), \
             patch.object(w,'error',side_effect=errors.append):
            assert w.commands['資料夾備份'].isEnabled()
            w.commands['資料夾備份'].trigger()
            if answer==yes:
                assert w.busy and not w.commands['批次重新命名'].isEnabled()
                assert w.statusBar().findChildren(QProgressBar)
                assert any(b.text()=='取消工作' for b in w.statusBar().findChildren(QPushButton))
                wait_for(lambda:not w.busy,'backup timed out')
            else: assert not w.busy
            QTest.qWait(30)
    backup_command(no)
    assert not results and not (dst/'子目錄').exists()
    backup_command(yes)
    assert '新複製：1' in results[-1] and '失敗：0' in results[-1]
    assert (dst/'空資料夾').is_dir() and (dst/'子目錄'/'文件.txt').read_bytes()==b'first'
    backup_command(yes)
    assert '新複製：0' in results[-1] and '相同略過：1' in results[-1]
    original.write_bytes(b'changed')
    backup_command(yes)
    assert (dst/'子目錄'/'文件.txt').read_bytes()==b'first'
    assert (dst/'子目錄'/'文件 (備份 1).txt').read_bytes()==b'changed'
    assert (dst/'保留.txt').read_bytes()==b'extra' and original.read_bytes()==b'changed'
    assert not errors,errors
    print('GUI backup: real QAction, confirmation cancel, first/repeat/versioned, progress, original bytes PASS',flush=True)
    # Sync uses real QAction and worker dispatch. Only folder selection and
    # confirmation are mocked; native-picker stability still requires real Windows QA.
    left=root/'sync-left';right=root/'sync-right';left.mkdir();right.mkdir()
    (left/'left.txt').write_bytes(b'left');(right/'right.txt').write_bytes(b'right')
    (left/'same-name.txt').write_bytes(b'conflict A');(right/'same-name.txt').write_bytes(b'conflict B')
    results.clear()
    def sync_command(approve):
        with patch.object(QFileDialog,'getExistingDirectory',side_effect=[str(left),str(right)]) as picker, \
             patch.object(w,'preview',return_value=approve) as preview, \
             patch.object(QMessageBox,'information',side_effect=lambda parent,title,message:results.append(message)), \
             patch.object(w,'error',side_effect=errors.append):
            w.commands['雙向差異預覽與補充（不刪除、不覆寫）'].trigger()
            assert w.busy and w.statusBar().findChildren(QProgressBar)
            wait_for(lambda:not w.busy,'sync timed out')
            QTest.qWait(30)
            assert preview.call_count==1 and picker.call_count==2
            assert all(call.kwargs['options'] & QFileDialog.Option.DontUseNativeDialog for call in picker.call_args_list)
    sync_command(False)
    assert not results and not (left/'right.txt').exists() and not (right/'left.txt').exists()
    sync_command(True)
    assert '已補充 2' in results[-1] and (left/'right.txt').read_bytes()==b'right' and (right/'left.txt').read_bytes()==b'left'
    assert (left/'same-name.txt').read_bytes()==b'conflict A' and (right/'same-name.txt').read_bytes()==b'conflict B'
    sync_command(True)
    assert '沒有缺漏' in results[-1] and not errors,errors
    print('GUI sync: QAction, preview cancel, two-way supplement, conflicts, repeat and progress PASS',flush=True)
    # Script only the folder/naming/preview choices; real QAction, worker scan,
    # publication and source retention are exercised in source and packaged QA.
    from PIL import Image
    other=root/'其他來源';other.mkdir();imported=root/'匯入目的';imported.mkdir()
    first=src/'a.jpg';second=other/'a.jpg'
    Image.new('RGB',(20,20),'red').save(first);Image.new('RGB',(20,20),'blue').save(second)
    originals={p.read_bytes() for p in (first,second)};results.clear()
    with patch.object(QFileDialog,'getExistingDirectory',side_effect=[str(src),str(other),str(imported)]), \
         patch.object(QMessageBox,'question',side_effect=[yes,no]), \
         patch.object(w,'naming_dialog',return_value=lambda p,i,date:p.name), \
         patch.object(w,'choose_import_extensions',return_value={'.jpg'}), \
         patch.object(w,'preview',return_value=True) as preview, \
         patch.object(QMessageBox,'information',side_effect=lambda parent,title,message:results.append(message)), \
         patch.object(w,'error',side_effect=errors.append):
        w.commands['SD Card／硬碟資料夾…'].trigger()
        wait_for(lambda:not w.busy,'multi-source import timed out')
        assert preview.call_count==1 and len(preview.call_args.args[1])==2
        assert len(results)==1 and not errors,errors
        assert {p.read_bytes() for p in imported.iterdir()}==originals
        assert {p.read_bytes() for p in (first,second)}==originals
        wait_for(lambda:len(w.paths)==2,'import folder did not refresh')
    print('GUI multi-source import: real QAction, recursive scan, safe publication and original bytes PASS',flush=True)
    # Exercise native organization via its actual QAction; keep the preview
    # cancellation separate from the approved move and verify exact restoration.
    wait_for(lambda:w.gallery.count()==2,'organization source gallery not ready')
    excluded=imported/'keep.png';Image.new('RGB',(20,20),'green').save(excluded);excluded_bytes=excluded.read_bytes()
    w.open_folder(imported,False);wait_for(lambda:w.gallery.count()==3,'mixed-extension gallery not ready')
    from naming_profiles import profile_namer
    namer=profile_namer({'layout':4,'custom':'{LOCATION}/{CATEGORY}','location':'整理','category':'旅行','dated':False})
    original_paths={p:p.read_bytes() for p in imported.iterdir() if p.suffix.casefold()=='.jpg'}
    original_ids={p:p.stat().st_ino for p in original_paths}
    def organize_command(approved):
        w.gallery.selectAll();assert set(w.selected())==set(original_paths)|{excluded}
        with patch.object(w,'naming_dialog',return_value=(imported,True,namer)), \
             patch.object(w,'choose_import_extensions',return_value={'.jpg'}), \
             patch.object(w,'preview',return_value=approved) as preview, \
             patch.object(QMessageBox,'question',return_value=yes), \
             patch.object(QMessageBox,'information',side_effect=lambda parent,title,message:results.append(message)), \
             patch.object(w,'error',side_effect=errors.append):
            w.commands['批次改名與歸檔…'].trigger()
            assert w.busy and w.statusBar().findChildren(QProgressBar)
            wait_for(lambda:not w.busy,'organization timed out')
            assert preview.call_count==1 and len(preview.call_args.args[1])==2
            assert not errors,errors
    organize_command(False)
    assert all(p.read_bytes()==b for p,b in original_paths.items()) and not (imported/'整理').exists()
    organize_command(True)
    for p,b in original_paths.items():
        q=imported/'整理'/'旅行'/p.name
        assert not p.exists() and q.read_bytes()==b and q.stat().st_ino==original_ids[p]
    with patch.object(QInputDialog,'getItem',side_effect=lambda parent,title,label,items,*args:(items[0],True)), \
         patch.object(QMessageBox,'question',return_value=yes), \
         patch.object(QMessageBox,'information',side_effect=lambda parent,title,message:results.append(message)), \
         patch.object(w,'error',side_effect=errors.append):
        w.commands['還原整理前的檔名與位置'].trigger()
        wait_for(lambda:not w.busy,'organization undo timed out')
        assert not errors,errors
    assert all(p.read_bytes()==b and p.stat().st_ino==original_ids[p] for p,b in original_paths.items())
    assert not any(p.is_file() for p in (imported/'整理').rglob('*'))
    assert excluded.read_bytes()==excluded_bytes
    wait_for(lambda:w.gallery.count()==3,'restored folder did not refresh')
    print('GUI native organization: preview cancel, actual QAction, no-copy move, undo, original bytes PASS',flush=True)
    # Hold a real file-operation worker until privacy lock has hidden the browser.
    # Use a temporary lock configuration, never the user's configuration.
    previous=w.lock_manager;manager=PrivacyLockManager(root/'lock.json')
    manager.enable_lock('OnlyQATest123',60)
    w.privacy.timer.stop();w.lock_manager=w.privacy.manager=manager
    release=Event();worker_finished=Event();calls=[]
    def worker():
        assert QThread.currentThread()!=app.thread()
        assert release.wait(10),'QA worker release timeout'
        worker_finished.set();return 'complete'
    try:
        w._rename_work(worker,calls.append,'QA isolated operation')
        assert w.busy
        manager.register_protected_windows([w]);manager.lock_now()
        assert not w.isVisible() and manager.state.locked
        release.set();wait_for(worker_finished.is_set,'QA worker did not finish')
        QTest.qWait(250)
        assert not calls and w.busy,'completion escaped privacy lock'
        assert manager.unlock('OnlyQATest123')
        wait_for(lambda:not w.busy,'unlock did not release completion')
        assert calls==['complete'] and w.isVisible() and w.isEnabled()
        assert manager.disable_lock('OnlyQATest123')
    finally:
        release.set()
        if manager.state.locked:manager.unlock('OnlyQATest123')
        w.lock_manager=w.privacy.manager=previous;w.privacy.timer.start()
    print('GUI privacy: actual worker completion deferred until unlock PASS',flush=True)
    # Actual staged-media preview with an isolated JPEG, not a physical device.
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QTableWidget
    from safe_file_engine import compute_sha256
    stage=root/'usb-staged';stage.mkdir();target=root/'usb-published';target.mkdir()
    image=stage/'IMG_0001.jpg';Image.new('RGB',(32,24),'purple').save(image);original_bytes=image.read_bytes()
    failures=[];seen=[];cleanup_calls=[];preview_dialog=[None]
    def close_view():
        viewer=app.activeModalWidget()
        try:
            assert viewer is not None and viewer is not preview_dialog[0]
            assert viewer.paths==[image] and not viewer.pix.isNull()
            assert viewer.pix.width()==32 and viewer.pix.height()==24
            seen.append(True)
        except Exception as exc:failures.append(exc)
        finally:
            if viewer is not None:viewer.reject()
    def open_view():
        dialog=app.activeModalWidget()
        if dialog is None or dialog.objectName()!='stagedMediaPreview':return
        timer.stop();preview_dialog[0]=dialog
        try:
            table=dialog.findChild(QTableWidget,'stagedMediaTable');assert table.rowCount()==1
            table.selectRow(0)
            button=dialog.findChild(QPushButton,'stagedMediaView');assert button is not None
            QTimer.singleShot(300,close_view);button.click()
        except Exception as exc:failures.append(exc)
        finally:dialog.reject()
    timer=QTimer(w);timer.timeout.connect(open_view);timer.start(50)
    with patch.object(w,'error',side_effect=errors.append):
        try:
            w.copy_plan([image],target,lambda p,i,date:p.name,groups={image:'DCIM'},expected_hashes={image:compute_sha256(image)},cleanup=lambda:cleanup_calls.append(True))
            wait_for(lambda:bool(cleanup_calls) or bool(errors),'staged preview cancel timed out')
            assert not failures,failures
            assert seen==[True] and cleanup_calls==[True] and not errors,errors
            assert not list(target.iterdir()) and image.read_bytes()==original_bytes
        finally:timer.stop();timer.deleteLater()
    print('GUI staged USB preview: actual JPEG viewer, cancel before publication, original bytes PASS',flush=True)
    # New full-device settings: no table, no preselect-20, keep names by default.
    from iphone_usb import Device, MediaItem
    from PySide6.QtWidgets import QLineEdit, QCheckBox, QDialogButtonBox
    full=[MediaItem(str(i),f'IMG_{i}.JPG','DCIM',100) for i in range(5001)]
    observed=[]
    def configure_full():
        dialog=app.activeModalWidget()
        if dialog is None or dialog.objectName()!='iphoneFullImport':return
        timer2.stop()
        try:
            assert not dialog.findChildren(QTableWidget)
            assert not dialog.findChild(QCheckBox,'iphoneRename').isChecked()
            dialog.findChild(QLineEdit,'iphoneDestination').setText(str(target))
            observed.append(True)
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        except Exception as exc:failures.append(exc);dialog.reject()
    timer2=QTimer(w);timer2.timeout.connect(configure_full);timer2.start(50)
    try:
        settings=w.iphone_import_settings(Device('fake','iPhone QA'),full)
        assert observed==[True] and not failures,failures
        assert settings[0]==target and not settings[1] and settings[2](Path('IMG_01.JPG'),0,None)=='IMG_01.JPG'
    finally:timer2.stop();timer2.deleteLater()
    print('GUI USB full-device 5001 settings: no table; preserve names default PASS (simulated listing)',flush=True)



def verify_native_capture(w, app, directory, output):
    """Capture real Windows pixels and deliver actual WM_MOUSEWHEEL to a native
    Qt child; no synthetic grabber or mocked user32. Only fixture crops saved.
    Same-process target deliberately bypasses external-window selection UI.
    """
    import os
    from PySide6.QtCore import Qt, QPoint
    from PySide6.QtGui import QColor, QPainter
    from PySide6.QtWidgets import QWidget
    from screen_capture import ScreenCaptureService, ScrollFrames
    from window_capture import (_user32, activate_window, visible_controls,
                                grab_window, scroll_down, capture_handle)

    if os.name!='nt':
        raise RuntimeError('Native capture QA requires an interactive Windows desktop')
    def color(y):
        band=y//4
        return ((17+band*7)%256,(37+band*11)%256,(73+band*13)%256)
    class Content(QWidget):
        def __init__(self,parent):
            super().__init__(parent)
            self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.offset=0
        def paintEvent(self,event):
            painter=QPainter(self)
            for y in range(0,self.height(),4):
                painter.fillRect(0,y,self.width(),min(4,self.height()-y),QColor(*color(y+self.offset)))
            painter.end()
        def wheelEvent(self,event):
            if event.angleDelta().y()<0:
                self.offset+=48;self.repaint();event.accept()
            else:event.ignore()
    def marker(image, x, y, width, height, expected):
        # Interior of a four-logical-pixel band, away from window frame edges.
        pixel=image.getpixel((int(x*image.width/width),int(y*image.height/height)))[:3]
        assert all(abs(a-b)<=3 for a,b in zip(pixel,expected)),(pixel,expected,image.size)
    fixture=QWidget(None,Qt.WindowType.Window|Qt.WindowType.FramelessWindowHint|Qt.WindowType.WindowStaysOnTopHint)
    fixture.setWindowTitle('PRISMORA isolated capture QA')
    fixture.setFixedSize(280,200)
    child=Content(fixture);child.setGeometry(20,20,240,160)
    w.hide()
    try:
        screen=app.primaryScreen();assert screen is not None
        area=screen.availableGeometry();assert area.width()>=300 and area.height()>=220
        fixture.move(area.center()-QPoint(140,100));fixture.show();child.show()
        parent_id=int(fixture.winId());child_id=int(child.winId())
        target=(parent_id,os.getpid(),fixture.windowTitle());control=(child_id,os.getpid(),'QA native child')
        fixture.raise_();fixture.activateWindow();child.setFocus();activate_window(target)
        wait_for(lambda:_user32().GetForegroundWindow()==parent_id,'Native capture desktop/foreground unavailable',timeout=5)
        QTest.qWait(250)
        assert child_id in {row[0] for row in visible_controls(target)},'Native child not enumerated'
        whole=grab_window(target,screen);first=grab_window(target,screen,control)
        marker(whole,52,30,280,200,color(10));marker(first,32,10,240,160,color(10))
        point=child.mapToGlobal(QPoint(32,8))-screen.geometry().topLeft()
        svc=ScreenCaptureService(Path(directory)/'capture-fixture')
        index=app.screens().index(screen)
        region,_=svc.capture_region((point.x(),point.y(),16,4),screen_index=index)
        assert all(abs(a-b)<=3 for a,b in zip(region.getpixel((region.width//2,region.height//2))[:3],color(10)))
        repeat,_=svc.repeat_last_region();assert repeat.tobytes()==region.tobytes()
        session=ScrollFrames();assert session.append(first)
        for offset in (48,96):
            scroll_down(target,control)
            wait_for(lambda:child.offset==offset,'Native scroll message not delivered',timeout=5)
            QTest.qWait(150)
            frame=grab_window(target,screen,control)
            marker(frame,32,10,240,160,color(10+offset))
            assert session.append(frame),'Real scrolled frame did not change'
        stitched=session.image()
        assert session.count==3
        expected_height=first.height*256/160
        assert abs(stitched.height-expected_height)<=2,(stitched.size,expected_height)
        assert stitched.crop((0,0,first.width,first.height)).tobytes()==first.tobytes()
        assert stitched.crop((0,stitched.height-frame.height,frame.width,stitched.height)).tobytes()==frame.tobytes()
        output=Path(output);output.mkdir(parents=True,exist_ok=True)
        first.save(output/'native_control_fixture.png');stitched.save(output/'native_scroll_fixture.png')
        fixture.hide();app.processEvents()
        try:capture_handle(target,control)
        except RuntimeError:pass
        else:raise AssertionError('Hidden native capture target was accepted')
        print('Native desktop QA: real screen region/repeat, HWND and child pixels, WM_MOUSEWHEEL and exact scroll stitching PASS',flush=True)
    finally:
        w.show();fixture.close();app.processEvents()


def verify_modeless_viewer(w,app,d):
    from PIL import Image
    root=Path(d)/'modeless-viewer-qa';root.mkdir()
    path=root/'preview.jpg';Image.new('RGB',(80,60),'blue').save(path)
    w.open_folder(root,False);wait_for(lambda:w.gallery.count()==1,'modeless viewer fixture not ready')
    w.gallery.setCurrentRow(0);w.view();viewer=w.viewer
    assert viewer is not None and viewer.isVisible() and not viewer.isModal()
    menu=viewer.make_viewer_menu()
    actions={action.text():action for action in menu.actions()}
    with patch.object(w.integration,'capture',return_value=None) as capture:
        actions['區域擷取'].trigger();capture.assert_called_once_with(region=True,viewer=viewer)
        capture.reset_mock();actions['全螢幕擷取'].trigger();capture.assert_called_once_with(region=False,viewer=viewer)
    menu.deleteLater()
    viewer.showMinimized();QTest.qWait(100)
    assert app.activeModalWidget() is None and w.isEnabled()
    w.search.setText('no matching file');assert w.gallery.count()==0
    w.search.clear();assert w.gallery.count()==1
    viewer.showNormal();QTest.qWait(50);viewer.reject();QTest.qWait(50)
    assert w.viewer is None and w.isEnabled() and path.exists()
    print('RC2 GUI modeless viewer: minimize, browser search, restore, close PASS',flush=True)


def verify_details_view(w,app,d):
    from PIL import Image
    from PySide6.QtCore import Qt
    assert w.timer.isActive(),'Details QA requires active media scheduler'
    print('RC2 GUI details: starting fixture and metadata scheduler',flush=True)
    root=Path(d)/'details-view-qa';root.mkdir()
    a=root/'a.jpg';b=root/'b.jpg';c=root/'c.png'
    exif=Image.Exif();exif[306]='2024:02:29 12:34:56'
    Image.new('RGB',(30,20),'blue').save(a,exif=exif)
    exif[306]='2025:03:01 12:34:56'
    Image.new('RGB',(70,40),'red').save(b,exif=exif)
    Image.new('RGB',(18,18),'white').save(c)
    w.open_folder(root,False);wait_for(lambda:w.gallery.count()==3,'details fixtures not ready')
    w.gallery.setCurrentRow(1);chosen=set(w.selected());generation=w.generation
    w.commands['詳細資料'].trigger();assert w.details_active() and w.detail_proxy.rowCount()==3
    assert set(w.selected())==chosen and w.generation==generation
    wait_for(lambda:len(w.detail_model.metadata)==3,'details metadata not loaded')
    print('RC2 GUI details: metadata received; checking sort/selection',flush=True)
    w.detail_table.sortByColumn(2,Qt.SortOrder.DescendingOrder);QTest.qWait(20)
    sizes=[Path(w.detail_proxy.index(i,0).data(Qt.ItemDataRole.UserRole)).stat().st_size for i in range(3)]
    assert sizes==sorted(sizes,reverse=True)
    assert set(w.selected())==chosen
    # Exercise actual mouse selection in ExtendedSelection mode, not selectRow(),
    # whose programmatic selection flags can depend on the current index.
    table=w.detail_table
    def click_row(row,modifiers=Qt.KeyboardModifier.NoModifier):
        index=w.detail_proxy.index(row,0)
        assert index.isValid()
        table.scrollTo(index);app.processEvents()
        rect=table.visualRect(index)
        assert rect.isValid() and table.viewport().rect().contains(rect.center()), ('row not visible',row,rect)
        QTest.mouseClick(table.viewport(),Qt.MouseButton.LeftButton,modifiers,rect.center())
        QTest.qWait(20)
        return Path(index.data(Qt.ItemDataRole.UserRole))
    def assert_selection(expected):
        detail=set(w.selected())
        gallery={Path(item.data(Qt.ItemDataRole.UserRole)) for item in w.gallery.selectedItems()}
        assert detail==expected and gallery==expected, ('detail/gallery selection mismatch',expected,detail,gallery)
    # Pick a different row first; then prove additive Ctrl-click and replacement.
    other=next(i for i in range(3) if Path(w.detail_proxy.index(i,0).data(Qt.ItemDataRole.UserRole)) not in chosen)
    first=click_row(other);assert_selection({first})
    second=click_row((other+1)%3,Qt.KeyboardModifier.ControlModifier);assert_selection({first,second})
    top=click_row(0);assert_selection({top})
    w.commands['全選'].trigger();assert len(w.detail_table.selectionModel().selectedRows(0))==3
    w.commands['取消選取'].trigger();assert not w.selected() and not w.detail_table.selectionModel().selectedRows(0)
    w.detail_table.sortByColumn(3,Qt.SortOrder.AscendingOrder)
    wait_for(lambda:not w.detail_full_sort,'details date sorting not complete')
    assert w.detail_model.metadata[str(a)]['width']==30
    assert w.detail_model.metadata[str(a)]['capture_date'].startswith('2024')
    assert w.detail_model.index(w.detail_model.rows[str(c)],3).data()=='未知'
    top=click_row(0);assert_selection({top});chosen=set(w.selected());w.commands['縮圖模式'].trigger()
    assert not w.details_active() and set(w.selected())==chosen and w.generation==generation
    print('RC2 GUI details: cached stats, metadata, sorting, selection, menu and no folder rescan PASS',flush=True)


def verify_external_editor(w,app,d):
    """Real QAction and safe-copy worker; never execute a fixture binary."""
    from PIL import Image
    from external_editor import EditorRegistry
    root=Path(d)/'external-editor-qa';root.mkdir()
    source=root/'source.jpg';Image.new('RGB',(32,24),'red').save(source);before=source.read_bytes()
    program=root/'Example Editor.exe';program.write_bytes(b'fixture, never executed')
    dest=root/'edit copy.jpg';registry=EditorRegistry(root/'registry.json');errors=[]
    w.open_folder(root,False);wait_for(lambda:w.gallery.count()==1,'external editor fixture not ready')
    w.gallery.setCurrentRow(0)
    with patch.object(w,'editor_registry',return_value=registry),patch.object(w,'error',side_effect=errors.append):
        with patch.object(QFileDialog,'getOpenFileName',return_value=(str(program),'')),patch.object(QInputDialog,'getText',return_value=('Example Editor',True)):
            w.commands['新增外部程式…'].trigger()
        assert registry.read()=={'Example Editor':str(program)}
        with patch.object(QInputDialog,'getItem',return_value=('Example Editor',True)),patch.object(QMessageBox,'question',return_value=QMessageBox.StandardButton.Yes),patch.object(QFileDialog,'getSaveFileName',return_value=(str(dest),'')),patch('external_editor.subprocess.Popen') as launch:
            w.commands['使用外部編輯器…'].trigger()
            wait_for(lambda:not w.busy,'external editor copy timed out')
            launch.assert_called_once_with([str(program),str(dest.resolve())],cwd=str(program.parent),shell=False)
            assert dest.read_bytes()==before and source.read_bytes()==before
            dest.write_bytes(b'edited copy')
            assert source.read_bytes()==before
        with patch.object(QInputDialog,'getItem',return_value=('Example Editor',True)):
            w.commands['移除外部程式…'].trigger()
        assert not registry.read() and program.exists() and not errors,errors
    print('RC2 GUI external editor: configuration, QAction, verified copy, mocked launch and original protection PASS',flush=True)


def verify_folder_context(w,app,d):
    """Actual menu actions target a tree folder, even when gallery is elsewhere."""
    from PySide6.QtWidgets import QApplication
    root=Path(d)/'folder-menu-qa';root.mkdir();other=root/'other';other.mkdir();selected=root/'clicked';selected.mkdir()
    source=selected/'needle.jpg';source.write_bytes(b'test contents')
    nested=selected/'nested';nested.mkdir();(nested/'needle2.jpg').write_bytes(b'more bytes')
    w.open_folder(other,False);wait_for(lambda:not w.paths,'other fixture not ready')
    menu=w.make_folder_context_menu(selected);actions={a.text():a for a in menu.actions() if not a.isSeparator()}
    assert set(actions)=={'開啟','新增子資料夾…','搜尋此資料夾…','在檔案總管開啟','複製路徑','剪下','複製','貼上','重新命名…','移至資源回收筒…','加入常用資料夾','常用資料夾…','移除常用資料夾…','還原資料夾索引…','內容…'}
    errors=[];messages=[]
    with patch.object(w,'error',side_effect=errors.append):
        actions['複製路徑'].trigger();assert QApplication.clipboard().text()==str(selected.resolve())
        with patch.object(QInputDialog,'getText',return_value=('child',True)):
            actions['新增子資料夾…'].trigger()
        assert (selected/'child').is_dir() and not (other/'child').exists()
        with patch.object(QInputDialog,'getText',return_value=('needle',True)):
            actions['搜尋此資料夾…'].trigger()
        wait_for(lambda:w.gallery.count()==2,'folder search missing nested files')
        assert w.folder==selected.resolve() and w.recursive.isChecked()
        with patch.object(QMessageBox,'information',side_effect=lambda parent,title,msg:messages.append(msg)):
            actions['內容…'].trigger();wait_for(lambda:not w.busy,'folder properties timeout')
        assert messages and '2 個' in messages[-1] and not errors,errors
        actions['複製'].trigger();assert w.folder_clipboard_source()==selected.resolve()
        destmenu=w.make_folder_context_menu(other)
        try:
            paste=next(a for a in destmenu.actions() if a.text()=='貼上');assert paste.isEnabled()
            with patch.object(QMessageBox,'question',return_value=QMessageBox.StandardButton.Yes),patch.object(QMessageBox,'information',side_effect=lambda parent,title,msg:messages.append(msg)):
                paste.trigger();wait_for(lambda:not w.busy,'folder copy timeout')
            target=other/selected.name
            assert (target/'needle.jpg').read_bytes()==source.read_bytes()
            assert (target/'nested'/'needle2.jpg').read_bytes()==b'more bytes' and (target/'child').is_dir()
            assert not errors,errors
            # Existing target must not be merged or overwritten on another paste.
            paste.trigger();assert errors and (target/'needle.jpg').read_bytes()==source.read_bytes();errors.clear()
        finally:destmenu.deleteLater()
    menu.deleteLater()
    # Isolate search/recursive controls from downstream fixtures.
    r=w.recursive.blockSignals(True);t=w.search.blockSignals(True)
    try:w.recursive.setChecked(False);w.search.clear()
    finally:w.recursive.blockSignals(r);w.search.blockSignals(t)
    print('RC2 GUI folder menu: captured tree path, new child, recursive search, clipboard, verified folder copy and background properties PASS',flush=True)
