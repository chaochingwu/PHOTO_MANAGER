"""Beta 10 integration candidate; native GUI validation pending."""
from PySide6.QtCore import QObject,QTimer,Qt,QRect
from PySide6.QtWidgets import QApplication,QInputDialog,QMessageBox,QFileDialog,QDialog,QLabel,QRubberBand
from image_editor import ImageEditorEngine,ImageEditorWindow
from screen_capture import pixmap_to_pil, ScrollFrames
from window_capture import visible_windows, visible_controls, activate_window, grab_window, scroll_down, escape_pressed
from shiboken6 import isValid

class Integration(QObject):
    def __init__(self,browser,state):
        super().__init__(browser); self.browser=browser; self.editors=[]
    def editor(self,image=None):
        engine=ImageEditorEngine()
        if image is None:
            selected=self.browser.selected()
            path=str(selected[0]) if len(selected)==1 and selected[0].suffix.lower() in ('.png','.jpg','.jpeg','.bmp','.webp','.heic','.heif') else ''
            if not path:path,_=QFileDialog.getOpenFileName(self.browser,'開啟影像',str(self.browser.folder),'影像 (*.png *.jpg *.jpeg *.bmp *.webp *.heic *.heif)')
            if not path:return
            try:engine.load_image(path)
            except (OSError,ValueError) as exc:return self.browser.error(exc)
        else:engine.base_image=image.convert('RGBA')
        w=ImageEditorWindow(engine);self.editors.append(w);w.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose);w.destroyed.connect(lambda:self.editors.remove(w) if w in self.editors else None);w.show()
    def capture_region(self):self.capture(True)
    def capture_delayed(self):
        seconds,ok=QInputDialog.getInt(self.browser,'延遲擷取','延遲秒數',5,1,30)
        if ok:self.capture(True,delay=seconds)
    def capture_repeat(self):
        if not getattr(self,'last_region',None):return self.browser.error('尚無上次擷取區域')
        self.capture(True,repeat=True)
    def capture_window(self):self.choose_target()
    def capture_control(self):self.choose_target(control=True)
    def capture_scroll(self):self.choose_target(scrolling=True)
    def choose_target(self,control=False,scrolling=False):
        if getattr(self,'capture_busy',False):return
        try:windows=visible_windows()
        except (OSError,RuntimeError) as exc:return self.browser.error(exc)
        if not windows:return self.browser.error('找不到可擷取的外部視窗，請先開啟目標視窗')
        labels=[f'{i+1}｜{title}' for i,(_,_,title) in enumerate(windows)]
        label,ok=QInputDialog.getItem(self.browser,'指定視窗擷取','選擇視窗；請保持視窗在最前方且未最小化',labels,0,False)
        if not ok:return
        target=windows[labels.index(label)];child=None
        if control or scrolling:
            try:controls=visible_controls(target)
            except (OSError,RuntimeError) as exc:return self.browser.error(exc)
            if control and not controls:return self.browser.error('找不到原生控制項；可改用區域擷取')
            choices=[f'{i+1}｜{title}' for i,(_,_,title) in enumerate(controls)]
            if scrolling:choices.insert(0,'整個視窗（建議選擇內容區控制項，排除固定標頭）')
            label,ok=QInputDialog.getItem(self.browser,'選擇擷取區域','選擇原生控制項／視窗',choices,0,False)
            if not ok:return
            index=choices.index(label)-(1 if scrolling else 0)
            if index>=0:child=controls[index]
        if scrolling and QMessageBox.question(self.browser,'自動捲動擷取','將向選定視窗送出逐步向下捲動指令；從目前位置開始，最多25段。請保持視窗在前景、不操作其他視窗；按住 Esc 可取消。畫面不再變化即停止，不保證到達文件最末端。只有唯一像素重疊才拼接。')!=QMessageBox.StandardButton.Yes:return
        self.capture(target=target,control=child,scrolling=scrolling,delay=2)
    def capture_viewer(self,viewer,region=False):
        # A staged preview is never exposed through this entry; only the main viewer.
        if not isValid(viewer) or self.browser.viewer is not viewer or viewer.closing or viewer.isMinimized() or not viewer.isVisible() or self.browser.busy or self.browser.lock_manager.state.locked:return
        self.capture(region=region,viewer=viewer)
    def capture(self,region=False,delay=0,repeat=False,target=None,control=None,scrolling=False,viewer=None):
        if getattr(self,'capture_busy',False):return
        screens=QApplication.screens()
        if not screens:return self.browser.error('找不到螢幕')
        screen=QApplication.primaryScreen()
        if viewer is not None:
            screen=viewer.screen()
            if screen not in screens:return self.browser.error('大圖所在螢幕已中斷連線')
            viewer.raise_();viewer.activateWindow()
        elif repeat:
            name,geometry,previous=self.last_region
            matches=[sc for sc in screens if sc.name()==name and sc.geometry()==geometry]
            if len(matches)!=1:return self.browser.error('上次螢幕配置已變更，請重新選取區域')
            screen=matches[0]
        elif target is None and len(screens)>1:
            labels=[f'{i+1}｜{sc.name()}｜{sc.geometry().width()} × {sc.geometry().height()}' for i,sc in enumerate(screens)]
            label,ok=QInputDialog.getItem(self.browser,'螢幕擷取','選擇螢幕',labels,screens.index(screen),False)
            if not ok:return
            screen=screens[labels.index(label)]
        self.capture_busy=True
        # Browser-owned viewer must remain visible for a screenshot of its screen.
        # Existing external-desktop capture continues to hide our windows.
        visible=[w for w in QApplication.topLevelWidgets() if w.isVisible() and not (viewer is not None and w in (viewer,self.browser))]
        for w in visible:w.hide()
        def finish():
            self.capture_busy=False
            for w in visible:
                if isValid(w):w.show()
        def grab():
            im=None; failure=None
            try:
                if screen not in QApplication.screens():raise RuntimeError('選取的螢幕已中斷連線')
                if viewer is not None and (not isValid(viewer) or viewer.closing or not viewer.isVisible() or viewer.isMinimized() or viewer.screen()!=screen or self.browser.viewer is not viewer):raise RuntimeError('大圖已關閉、移動或最小化，請重新擷取')
                if target is not None:
                    im=grab_window(target,screen,control)
                else:
                    im=desktop_image()
            except Exception as e:
                failure=e
            finally:
                finish()
            if failure is not None:self.browser.error(failure)
            elif im is not None:self.editor(im)
        def desktop_image():
            pix=screen.grabWindow(0)
            im=pixmap_to_pil(pix)
            if region:
                if repeat:
                    r=previous;dw,dh=screen.geometry().width(),screen.geometry().height()
                else:
                    dialog=RegionPicker(pix,screen.geometry());dialog.exec()
                    if dialog.result()!=QDialog.DialogCode.Accepted:return
                    r=dialog.region;dw,dh=dialog.width(),dialog.height()
                    self.last_region=(screen.name(),QRect(screen.geometry()),QRect(r))
                w,h=im.size
                im=im.crop((int(r.left()*w/dw),int(r.top()*h/dh),int((r.right()+1)*w/dw),int((r.bottom()+1)*h/dh)))
            return im
        def scroll_capture():
            session=ScrollFrames();unchanged=0
            def step():
                nonlocal unchanged
                try:
                    if escape_pressed():raise RuntimeError('已取消長圖擷取')
                    if screen not in QApplication.screens():raise RuntimeError('螢幕已中斷連線')
                    changed=session.append(grab_window(target,screen,control))
                    unchanged=0 if changed else unchanged+1
                    if unchanged>=2:
                        if session.count<2:raise RuntimeError('目標沒有可驗證的捲動變化，請改選內容區或區域擷取')
                        im=session.image();finish();self.editor(im)
                        QMessageBox.information(self.browser,'長圖擷取',f'已拼接 {session.count} 段，因畫面不再變化而停止；請確認是否已到文件末端。')
                        return
                    if session.count>=session.max_frames:
                        raise RuntimeError('已達長圖段數上限，未輸出不完整長圖；請縮小範圍或分段擷取')
                    scroll_down(target,control)
                    QTimer.singleShot(650,step)
                except Exception as exc:
                    finish();self.browser.error(exc)
            step()
        if target is not None:
            try:activate_window(target)
            except (OSError,RuntimeError) as exc:
                finish()
                return self.browser.error(exc)
        QTimer.singleShot(max(350,delay*1000),scroll_capture if scrolling else grab)


class RegionPicker(QDialog):
    def __init__(self,pix,geometry):
        super().__init__();self.setWindowFlags(Qt.WindowType.FramelessWindowHint|Qt.WindowType.WindowStaysOnTopHint);self.setGeometry(geometry)
        self.label=QLabel(self);self.label.setGeometry(self.rect());self.label.setScaledContents(True);self.label.setPixmap(pix);self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.band=QRubberBand(QRubberBand.Shape.Rectangle,self);self.start=None;self.region=QRect();self.setCursor(Qt.CursorShape.CrossCursor)
    def mousePressEvent(self,e):
        if e.button()==Qt.MouseButton.LeftButton:self.start=e.position().toPoint();self.band.setGeometry(QRect(self.start,self.start));self.band.show()
    def mouseMoveEvent(self,e):
        if self.start is not None:self.band.setGeometry(QRect(self.start,e.position().toPoint()).normalized().intersected(self.rect()))
    def mouseReleaseEvent(self,e):
        if self.start is None:return
        self.region=QRect(self.start,e.position().toPoint()).normalized().intersected(self.rect());self.start=None
        if self.region.width()>2 and self.region.height()>2:self.accept()
        else:self.band.hide()
