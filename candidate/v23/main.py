"""PRISMORA V2.3 Beta 11 RC2 — independent Windows browser and safe copy UI."""
from __future__ import annotations
import os, sys, datetime, traceback, logging, faulthandler
from pathlib import Path
from queue import SimpleQueue, Empty
from PySide6.QtCore import Qt, QSize, QDir, Signal, QRunnable, QThreadPool, QUrl, QTimer, QEvent, QModelIndex
from viewer_zoom import zoom_geometry
from window_placement import nearest_screen, fit_window, drag_window
from details_view import create_details,select_rows
from inplace_rename import plan_names, execute as execute_rename
from beta10_integration import Integration
from external_editor import EditorRegistry, executable, copy_for_editor, launch_copy, FORMATS as EDITOR_FORMATS
from privacy_lock import PrivacyLockManager, PrivacyController, NonBypassableLockDialog
from library_scan import scan_files,recycle_files,scan_import_sources,removal_ranges
from folder_actions import checked_folder, create_child, folder_contents, plan_folder_copy, execute_folder_copy
from ui_theme import stylesheet,ASSETS
from dialog_chrome import install_dialog_chrome
from build_info import PRODUCT_NAME, VERSION, BUILD, BUILD_DATE, BUILD_COMMIT
from about_dialog import create_about

from PySide6.QtGui import QAction, QIcon, QImage, QPixmap, QDesktopServices, QKeySequence, QFont, QFontDatabase, QFontMetrics, QRawFont, QCursor
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QSplitter,QFileSystemModel,QTreeView,QListWidget,QListWidgetItem,QLabel,QVBoxLayout,QHBoxLayout,QLineEdit,QToolBar,QSlider,QFileDialog,QMessageBox,QInputDialog,QDialog,QDialogButtonBox,QTableWidget,QTableWidgetItem,QAbstractItemView,QMenu,QMenuBar,QFormLayout,QCheckBox,QPushButton,QPlainTextEdit,QScrollArea,QComboBox,QSpinBox,QStackedWidget,QTabWidget,QStyle,QToolButton,QFrame,QSizeGrip,QSizePolicy,QProgressBar,QWidgetAction)
from PIL import Image, ImageOps
try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError: pass
from safe_file_engine import SafeFileEngine, SafetyError, compute_sha256
from jpeg_metadata import normalized_date
from capture_date_inplace import plan_dates, apply_dates
from import_export import ImportExportManager, find_existing_imports, verify_existing_imports
from iphone_usb import IPhoneUSB, ShellBridge, publish_staged_media
import tempfile, threading, shutil
from folder_sync import FolderSyncManager
from folder_backup import backup
from takeout import MEDIA, reject_links, TakeoutWorkspace
from catalog_db import CatalogDatabase
from tag_editor_dialog import TagEditorDialog
from catalog_search import search_text, split_tags, path_key, matching_keys, favorite_paths, file_matches, scan_tag_catalog
from metadata_reader import read_metadata
from metadata_display import pages
from video_thumbnail import VideoThumbnail
from naming import NamingPresets
from rule_editor import RuleEditor
from naming_profiles import NamingProfiles, profile_namer, archive_namer, validate_profile
from screenshot_archive import IMAGE_EXTS
from thumbnail_cache import ThumbnailCache
from duplicate_recovery import DuplicateRecovery, reconcile_duplicate_metadata
from organize import RecoverableOrganizer, preview_organize, in_recovery, select_organize_formats
from organize_catalog import reconcile_organize_catalog as reconcile_organize_metadata
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtMultimediaWidgets import QVideoWidget
STATE=Path(os.environ.get('LOCALAPPDATA',str(Path.home()/'.photo_manager')))/'PHOTO_MANAGER_V23'
VIDEO={'.mp4','.mov','.m4v','.avi','.mkv','.3gp'}

def image_preview(path,size):
    with Image.open(path) as im:
        im=ImageOps.exif_transpose(im); im.thumbnail((size,size)); im=im.convert('RGBA')
        data=im.tobytes('raw','RGBA')
        return QImage(data,im.width,im.height,im.width*4,QImage.Format.Format_RGBA8888).copy()

class QueueJob(QRunnable):
    def __init__(self,fn,results,done,fail):
        super().__init__();self.fn=fn;self.results=results;self.done=done;self.fail=fail
    def run(self):
        try:self.results.put((self.done,self.fn()))
        except Exception as exc:self.results.put((self.fail,str(exc)))

class Gallery(QListWidget):
    zoom=Signal(int)
    THUMB_LIMIT=256

    def clear_thumbnail_refs(self):
        self.thumbnail_refs={}

    def touch_thumbnail(self,path):
        refs=getattr(self,'thumbnail_refs',None)
        if refs is not None and path in refs:
            refs[path]=refs.pop(path)

    def remember_thumbnail(self,path,icon,index,cache):
        # The index is invalid after a model reset. Do not search
        # the full library or attach a stale callback to a new item.
        if not index.isValid():return
        item=self.item(index.row())
        if item is None or item.data(Qt.ItemDataRole.UserRole)!=path:return
        refs=getattr(self,'thumbnail_refs',None)
        if refs is None:self.clear_thumbnail_refs();refs=self.thumbnail_refs
        refs.pop(path,None)
        refs[path]=index
        cache[path]=icon
        item.setIcon(icon)
        while len(refs)>self.THUMB_LIMIT:
            old=next(iter(refs));idx=refs.pop(old)
            cache.pop(old,None)
            if idx.isValid():
                previous=self.item(idx.row())
                if previous is not None and previous.data(Qt.ItemDataRole.UserRole)==old:
                    fallback=self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay) if Path(old).suffix.lower() in VIDEO else QIcon()
                    previous.setIcon(fallback)

    def visible_start(self, top):
        # Icon rows flow left to right. Single-column list mode also
        # has monotonic vertical coordinates. Other layouts fall back.
        if self.flow()!=QListWidget.Flow.LeftToRight and self.isWrapping():
            return 0
        lo,hi=0,self.count()
        while lo<hi:
            mid=(lo+hi)//2
            rect=self.visualItemRect(self.item(mid))
            if not rect.isValid():
                return 0
            if rect.bottom()<top:lo=mid+1
            else:hi=mid
        return lo
    def wheelEvent(self,e):
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier: self.zoom.emit(16 if e.angleDelta().y()>0 else -16); e.accept()
        else: super().wheelEvent(e)

class Viewer(QDialog):
    def __init__(self,paths,index,parent):
        super().__init__(parent); self.paths=paths; self.i=index; self.scale=1.; self.resize(1050,760); self.setWindowFlag(Qt.WindowType.FramelessWindowHint,True); self.setWindowState(Qt.WindowState.WindowFullScreen)
        l=QVBoxLayout(self); top=QHBoxLayout(); l.addLayout(top); self.counter=QLabel(); back=QPushButton('返回'); back.clicked.connect(self.reject); top.addWidget(back); top.addWidget(self.counter); top.addStretch(1)
        for symbol,tip,fn in [('minimize','最小化',self.showMinimized),('maximize','最大化／還原',self.fullscreen),('close','關閉',self.reject)]:
            b=QToolButton(self);b.setIcon(QIcon(str(ASSETS/(symbol+'.svg'))));b.setIconSize(QSize(16,16));b.setToolTip(tip);b.setAccessibleName(tip);b.setFixedSize(32,30);b.clicked.connect(fn);top.addWidget(b)
            if symbol=='close':b.setObjectName('windowClose')
        self.scroll=QScrollArea(); self.label=QLabel(alignment=Qt.AlignmentFlag.AlignCenter); self.scroll.setWidget(self.label); self.scroll.setWidgetResizable(False); self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter); self.drag=None; self.stack=QStackedWidget(); self.stack.addWidget(self.scroll); self.video=QVideoWidget(); self.stack.addWidget(self.video); self.scroll.viewport().installEventFilter(self); self.label.installEventFilter(self); l.addWidget(self.stack,1); self.player=QMediaPlayer(self); self.audio=QAudioOutput(self); self.player.setAudioOutput(self.audio); self.player.setVideoOutput(self.video)
        self.video_status=QLabel();l.addWidget(self.video_status);self.seek=QSlider(Qt.Orientation.Horizontal);self.seek.setRange(0,0);l.addWidget(self.seek);self.seek.sliderMoved.connect(self.player.setPosition);self.player.durationChanged.connect(lambda d:self.seek.setRange(0,max(0,min(d,2147483647))));self.player.positionChanged.connect(self.video_position);self.player.errorOccurred.connect(self.video_error);self.player.mediaStatusChanged.connect(self.video_state);self.audio.setVolume(.7);self.video_status.hide();self.seek.hide()
        self.video_controls=QWidget(); controls=QHBoxLayout(self.video_controls); controls.setContentsMargins(0,0,0,0); l.addWidget(self.video_controls)
        self.play_button=QPushButton('播放'); self.play_button.clicked.connect(self.play_pause); controls.addWidget(self.play_button)
        self.player.playbackStateChanged.connect(lambda state:self.play_button.setText('暫停' if state==QMediaPlayer.PlaybackState.PlayingState else '播放'))
        for text,fn in [('停止',self.player.stop),('上一個',lambda:self.step(-1)),('下一個',lambda:self.step(1)),('全螢幕',self.fullscreen)]:
            b=QPushButton(text); b.clicked.connect(fn); controls.addWidget(b)
        controls.addStretch(); mute=QPushButton('靜音'); mute.setCheckable(True); mute.toggled.connect(self.audio.setMuted); controls.addWidget(mute)
        volume=QSlider(Qt.Orientation.Horizontal); volume.setRange(0,100); volume.setValue(70); volume.setFixedWidth(120); volume.setToolTip('音量'); volume.valueChanged.connect(lambda value:self.audio.setVolume(value/100)); controls.addWidget(volume); self.video_controls.hide()
        bar=QHBoxLayout(); l.addLayout(bar)
        for text,fn in [('上一張',lambda:self.step(-1)),('下一張',lambda:self.step(1)),('−',lambda:self.zoom(.8)),('+',lambda:self.zoom(1.25)),('適合視窗',self.reset),('原始大小',self.original),('全螢幕',self.fullscreen),('外部開啟',self.external)]:
            b=QPushButton(text); b.clicked.connect(fn); bar.addWidget(b)
        self.film=QListWidget(); self.film.setViewMode(QListWidget.ViewMode.IconMode); self.film.setFlow(QListWidget.Flow.LeftToRight); self.film.setWrapping(False); self.film.setMaximumHeight(125); self.film.setStyleSheet("QListWidget::item:selected{background:#285b91;border:3px solid #66b5ff;color:white}"); self.film.setIconSize(QSize(88,88)); self.film.setGridSize(QSize(112,112)); self.loaded=set(); self.film_jobs=set(); self.film_pool=QThreadPool(self); self.film_pool.setMaxThreadCount(2); self.film_results=SimpleQueue(); self.closing=False; self.film_timer=QTimer(self); self.film_timer.timeout.connect(self.drain_film); self.film_timer.start(30); l.addWidget(self.film)
        self.film_toggle=QPushButton('收合縮圖列 ▾'); self.film_toggle.setCheckable(True); self.film_toggle.setChecked(True); bar.addWidget(self.film_toggle); self.film_toggle.toggled.connect(self.toggle_film)
        for p in paths: self.film.addItem(p.name)
        self.film.currentRowChanged.connect(self.jump); self.show_photo()
    def toggle_film(self,visible):
        self.film.setVisible(visible); self.film_toggle.setText('收合縮圖列 ▾' if visible else '展開縮圖列 ▴'); QTimer.singleShot(0,self.draw)
        if visible:self.queue_film()
    def video_position(self,pos):
        if not self.seek.isSliderDown():self.seek.setValue(pos)
        if self.stack.currentWidget()==self.video and self.player.error()==QMediaPlayer.Error.NoError:self.video_status.setText(f"播放時間 {pos//1000} / {self.player.duration()//1000} 秒")
    def video_error(self,*_):
        if self.stack.currentWidget()==self.video:self.video_status.setText("影片播放失敗："+self.player.errorString()+"；可按外部開啟使用系統播放器。")
    def video_state(self,status):
        if self.stack.currentWidget()==self.video and status==QMediaPlayer.MediaStatus.LoadingMedia:self.video_status.setText("讀取影片中…")
    def play_pause(self):
        if self.stack.currentWidget()!=self.video:return
        if self.player.playbackState()==QMediaPlayer.PlaybackState.PlayingState:self.player.pause()
        else:self.player.play()
    def queue_film(self):
        if self.closing or not self.film_toggle.isChecked():return
        for idx in range(max(0,self.i-4),min(len(self.paths),self.i+5)):
            if len(self.film_jobs)>=12:break
            if idx in self.loaded:continue
            self.loaded.add(idx); p=self.paths[idx]
            if p.suffix.lower() in VIDEO:
                self.film.item(idx).setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay));continue
            self.film_jobs.add(idx)
            def done(img,idx=idx):
                self.film_jobs.discard(idx)
                if not self.closing:self.film.item(idx).setIcon(QIcon(QPixmap.fromImage(img)));self.queue_film()
            def fail(e,idx=idx):self.film_jobs.discard(idx)
            self.film_pool.start(QueueJob(lambda p=p:image_preview(p,128),self.film_results,done,fail))
    def drain_film(self):
        # Owned GUI timer; no widget calls from a worker-thread Python closure.
        if self.closing:return
        for _ in range(12):
            try:callback,value=self.film_results.get_nowait()
            except Empty:return
            callback(value)
    def done(self,result):
        if self.closing:return
        self.closing=True;self.film_timer.stop()
        self.player.stop();self.player.setSource(QUrl());self.film_pool.clear();self.film_pool.waitForDone()
        while not self.film_results.empty():self.film_results.get_nowait()
        self.film_jobs.clear();super().done(result)
    def external(self): QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.paths[self.i])))
    def jump(self,i):
        if i>=0 and i!=self.i: self.i=i; self.scale=1.; self.show_photo()
    def step(self,delta): self.jump(max(0,min(len(self.paths)-1,self.i+delta)))
    def zoom(self,f,anchor=None):
        if not hasattr(self,'pix') or self.pix.isNull() or self.stack.currentWidget()!=self.scroll:return
        vp=self.scroll.viewport(); anchor=anchor or vp.rect().center(); old=self.label.size(); h=self.scroll.horizontalScrollBar(); v=self.scroll.verticalScrollBar(); x,y=h.value(),v.value()
        self.scale=max(.1,min(8,self.scale*f)); self.draw()
        nx,ny=zoom_geometry(old.width(),old.height(),self.label.width(),self.label.height(),x,y,anchor.x(),anchor.y(),vp.width(),vp.height()); h.setValue(nx);v.setValue(ny)
    def reset(self): self.scale=1.; self.draw()
    def original(self):
        if not hasattr(self,'pix') or self.pix.isNull():return
        sz=self.scroll.viewport().size(); self.scale=max(self.pix.width()/max(1,sz.width()),self.pix.height()/max(1,sz.height())); self.draw()
    def fullscreen(self):
        if self.isFullScreen():self.showMaximized()
        else:self.showFullScreen()
    def eventFilter(self,obj,e):
        if hasattr(self,'stack') and obj in (self.label,self.scroll.viewport()) and self.stack.currentWidget()==self.scroll:
            t=e.type()
            if t==QEvent.Type.Wheel and e.angleDelta().y():
                point=self.scroll.viewport().mapFromGlobal(e.globalPosition().toPoint());self.zoom(1.2**(e.angleDelta().y()/120),point);return True
            if t==QEvent.Type.MouseButtonPress and e.button()==Qt.MouseButton.LeftButton:
                self.drag=e.globalPosition().toPoint();self.label.setCursor(Qt.CursorShape.ClosedHandCursor);return True
            if t==QEvent.Type.MouseMove and self.drag is not None:
                point=e.globalPosition().toPoint();delta=point-self.drag;self.drag=point;h=self.scroll.horizontalScrollBar();v=self.scroll.verticalScrollBar();h.setValue(h.value()-delta.x());v.setValue(v.value()-delta.y());return True
            if t==QEvent.Type.MouseButtonRelease and self.drag is not None:
                self.drag=None;self.label.unsetCursor();return True
            if t==QEvent.Type.Resize and obj==self.scroll.viewport() and self.scale==1.:QTimer.singleShot(0,self.draw)
        return super().eventFilter(obj,e)
    def make_viewer_menu(self):
        menu=QMenu(self)
        for label,fn in [('上一張',lambda:self.step(-1)),('下一張',lambda:self.step(1)),('適合視窗',self.reset),('原始大小',self.original),('全螢幕',self.fullscreen)]:
            menu.addAction(label,fn)
        owner=self.parentWidget()
        if getattr(owner,'viewer',None) is self:
            menu.addSeparator()
            menu.addAction('區域擷取',lambda:owner.integration.capture_viewer(self,True))
            menu.addAction('全螢幕擷取',lambda:owner.integration.capture_viewer(self,False))
        menu.addSeparator();menu.addAction('外部開啟',self.external);menu.addAction('關閉',self.reject)
        return menu
    def contextMenuEvent(self,event):
        menu=self.make_viewer_menu()
        try:menu.exec(event.globalPos())
        finally:menu.deleteLater()
        event.accept()
    def keyPressEvent(self,e):
        if e.key()==Qt.Key.Key_Left: self.step(-1)
        elif e.key()==Qt.Key.Key_Right: self.step(1)
        elif e.key()==Qt.Key.Key_F11:self.fullscreen()
        elif e.key()==Qt.Key.Key_Escape:self.reject()
        else: super().keyPressEvent(e)
    def show_photo(self):
        p=self.paths[self.i]; self.counter.setText(f"{self.i+1} / {len(self.paths)}  {p.name}"); self.setWindowTitle(p.name); self.film.blockSignals(True); self.film.setCurrentRow(self.i); self.film.blockSignals(False); self.queue_film(); self.player.stop(); self.player.setSource(QUrl())
        if p.suffix.lower() in VIDEO:
            self.stack.setCurrentWidget(self.video);self.pix=QPixmap();self.video_status.setText("讀取影片中…");self.video_status.show();self.seek.show();self.video_controls.show();self.seek.setRange(0,0); self.player.setSource(QUrl.fromLocalFile(str(p))); self.player.play(); return
        self.stack.setCurrentWidget(self.scroll);self.video_status.hide();self.seek.hide();self.video_controls.hide()
        try: self.pix=QPixmap.fromImage(image_preview(p,8192)); self.draw()
        except Exception: self.pix=QPixmap(); self.label.setText('無法內部預覽，請使用外部開啟。')
    def draw(self):
        if self.closing:return
        if not hasattr(self,'pix') or self.pix.isNull():return
        sz=self.scroll.viewport().size(); self.label.setPixmap(self.pix.scaled(max(100,int(sz.width()*self.scale)),max(100,int(sz.height()*self.scale)),Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
        self.label.setFixedSize(self.label.pixmap().size())

class Browser(QMainWindow):
    def __init__(self, lock_manager=None):
        from indexed_folder_recycle import list_archives
        from folder_move_dev13 import _read_intent
        with CatalogDatabase(STATE/'catalog.sqlite') as probe:
            if _read_intent(probe) is not None or list_archives(probe,pending_only=True):
                raise RuntimeError('未結案資料夾操作，請先完成啟動復原')
        super().__init__(); self.lock_manager=lock_manager or PrivacyLockManager(STATE/'privacy_lock.json'); self.setWindowTitle(f'{PRODUCT_NAME} V{VERSION}｜Build {BUILD}'); self.resize(1400,850); self.setWindowIcon(QIcon(str(ASSETS/'app.ico'))); self.setWindowFlag(Qt.WindowType.FramelessWindowHint,True)
        STATE.mkdir(parents=True,exist_ok=True); self.db=CatalogDatabase(STATE/'catalog.sqlite'); self.engine=SafeFileEngine(STATE/'operations'); self.organizer=RecoverableOrganizer(self.engine); self.duplicates=DuplicateRecovery(self.engine); self.thumb_cache=ThumbnailCache(STATE/'thumbnails.sqlite', persistent=True); self.presets=NamingPresets(STATE/'naming_presets.json'); self.profiles=NamingProfiles(STATE/'naming_profiles.json'); self.pool=QThreadPool(self); self.pool.setMaxThreadCount(4); self.media_pool=QThreadPool(self); self.media_pool.setMaxThreadCount(3); self.media_epoch=0; self.viewer=None; self.results=SimpleQueue(); self.busy=False; self.generation=0; self.folder=Path.home(); self.paths=[]; self.hist=[]; self.hidx=-1; self.thumb_size=128; self.thumbs={}; self.pending=set(); self.filter_mode='all'; self.stage=None; self.collection=False;self.selection_epoch=0;self.video_thumb=VideoThumbnail(self); self.usb_cancel=None; self.usb_pool=QThreadPool(self); self.usb_pool.setMaxThreadCount(1)
        root=QWidget(); self.setCentralWidget(root); outer=QVBoxLayout(root); outer.setContentsMargins(6,6,6,6);outer.setSpacing(5)
        nav=QHBoxLayout(); outer.addLayout(nav)
        self.address=QLineEdit(); self.address.returnPressed.connect(lambda:self.open_folder(Path(self.address.text()))); nav.addWidget(self.address,1)
        self.recursive=QCheckBox("包含子資料夾");self.recursive.setChecked(False);nav.addWidget(self.recursive);self.recursive.toggled.connect(lambda _:self.open_folder(self.folder,False))
        self.extensions=QPushButton("副檔名 ▾");self.extension_menu=QMenu(self.extensions);self.extensions.setMenu(self.extension_menu);nav.addWidget(self.extensions);self.ext_filter=None
        self.catalog_search=False;self.catalog_unavailable=0;self.catalog_cancel=None
        self.search_timer=QTimer(self);self.search_timer.setSingleShot(True);self.search_timer.setInterval(180);self.search_timer.timeout.connect(self._run_catalog_search)
        self.search=QLineEdit();self.search.setPlaceholderText('搜尋目前資料夾：檔名／TAG');self.search.setClearButtonEnabled(True);self.search.textChanged.connect(self._search_changed);self.search.returnPressed.connect(self._search_submit);nav.addWidget(self.search)
        self.catalog_button=QPushButton('全庫 TAG');self.catalog_button.setCheckable(True);self.catalog_button.setToolTip('搜尋所有已建立 TAG 的照片，不掃描未建立索引的磁碟');self.catalog_button.clicked.connect(self._toggle_catalog_search);nav.addWidget(self.catalog_button)
        split=QSplitter(); outer.addWidget(split,1); self.tree=QTreeView(); self.fs=QFileSystemModel(self); self.fs.setFilter(QDir.Filter.Dirs|QDir.Filter.NoDotAndDotDot|QDir.Filter.Drives); self.fs.setRootPath(''); self.tree.setModel(self.fs); self.tree.setHeaderHidden(True)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu);self.tree.customContextMenuRequested.connect(self.folder_context)
        for i in range(1,4): self.tree.hideColumn(i)
        self.tree.clicked.connect(lambda idx:self.open_folder(Path(self.fs.filePath(idx)))); left=QFrame();left.setObjectName("panel");ll=QVBoxLayout(left);ll.setContentsMargins(1,1,1,1);ll.setSpacing(3);title=QLabel("資料夾");title.setObjectName("panelTitle");ll.addWidget(title);ll.addWidget(self.tree,1);self.fav_button=QPushButton("♥ 我的最愛（全部資料夾）");self.fav_button.clicked.connect(self.open_favorites);ll.addWidget(self.fav_button);self.common_button=QPushButton('常用資料夾');self.common_button.clicked.connect(lambda:self.choose_common_folder());ll.addWidget(self.common_button);self.folder_button=QPushButton("返回目前資料夾");self.folder_button.clicked.connect(lambda:self.open_folder(self.folder,False));ll.addWidget(self.folder_button);split.addWidget(left)
        self.gallery=Gallery(); self.gallery.setViewMode(QListWidget.ViewMode.IconMode); self.gallery.setResizeMode(QListWidget.ResizeMode.Adjust); self.gallery.setMovement(QListWidget.Movement.Static); self.gallery.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection); self.gallery.setWordWrap(False); self.gallery.setSpacing(2); self.gallery.setStyleSheet("QListWidget::item{border:3px solid transparent;padding:3px} QListWidget::item:selected{background:#285b91;border:3px solid #66b5ff;color:white} QListWidget::item:hover:!selected{background:#414141}"); self.gallery.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu); self.gallery.customContextMenuRequested.connect(self.context); self.gallery.itemDoubleClicked.connect(lambda _:self.view()); self.selection_timer=QTimer(self);self.selection_timer.setSingleShot(True);self.selection_timer.setInterval(100);self.selection_timer.timeout.connect(self.selection_changed);self.gallery.itemSelectionChanged.connect(self.schedule_selection); self.gallery.zoom.connect(lambda d:self.slider.setValue(self.slider.value()+d))
        self.browser_stack=QStackedWidget();self.browser_stack.addWidget(self.gallery);self.detail_table,self.detail_model,self.detail_proxy=create_details(self.browser_stack);self.browser_stack.addWidget(self.detail_table);split.addWidget(self.browser_stack)
        self.detail_sync=False;self.detail_pending=None;self.detail_epoch=0;self.detail_cursor=0;self.detail_full_sort=False;self.file_stats={}
        self.detail_table.selectionModel().selectionChanged.connect(self.detail_selection_changed);self.detail_table.doubleClicked.connect(lambda _:self.view());self.detail_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu);self.detail_table.customContextMenuRequested.connect(self.detail_context);self.detail_table.horizontalHeader().sortIndicatorChanged.connect(self.detail_sort_requested)
        side=QFrame();side.setObjectName("panel"); r=QVBoxLayout(side);r.setContentsMargins(5,1,5,5);r.setSpacing(5);title=QLabel("照片資訊");title.setObjectName("panelTitle");r.addWidget(title); self.preview_label=QLabel('選取照片',alignment=Qt.AlignmentFlag.AlignCenter); self.preview_label.setMinimumHeight(190); r.addWidget(self.preview_label); self.info_tabs=QTabWidget();self.info_pages=[]
        for tab in ("基本資訊","EXIF","GPS","原始資料"):
            edit=QPlainTextEdit();edit.setReadOnly(True);self.info_pages.append(edit);self.info_tabs.addTab(edit,tab)
        self.info=self.info_pages[0];r.addWidget(self.info_tabs,1); split.addWidget(side); self.tree.setMinimumWidth(170); split.setSizes([290,820,290]); split.setStretchFactor(1,1)
        footer=QHBoxLayout(); outer.addLayout(footer); self.count=QLabel(); footer.addWidget(self.count,1); footer.addWidget(QLabel('縮圖')); self.slider=QSlider(Qt.Orientation.Horizontal); self.slider.setRange(64,256); self.slider.setValue(128); self.slider.setMaximumWidth(190); self.slider.valueChanged.connect(self.set_zoom); footer.addWidget(self.slider); self.set_zoom(128)
        self.cancel_usb_button=QPushButton('取消 USB 讀取'); self.cancel_usb_button.clicked.connect(self.cancel_usb); self.cancel_usb_button.hide(); footer.addWidget(self.cancel_usb_button);footer.addWidget(QSizeGrip(self))
        self.tree.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn); self.gallery.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        for page in self.info_pages: page.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.integration=Integration(self,STATE); self.privacy=PrivacyController(self,self.lock_manager); self.make_menus(); self.result_timer=QTimer(self);self.result_timer.timeout.connect(self.drain_results);self.result_timer.start(15); self.timer=QTimer(self); self.timer.timeout.connect(self.queue_thumbs); self.timer.start(100); self.open_folder(self.folder)
        self.setStyleSheet(stylesheet())
    def work(self,fn,done,fail=None,pool=None):
        (pool or self.pool).start(QueueJob(fn,self.results,done,fail or self.error))
    def drain_results(self):
        if self.lock_manager.state.locked:return
        for _ in range(32):
            try:callback,value=self.results.get_nowait()
            except Empty:return
            try:callback(value)
            except Exception as exc:logging.exception('GUI callback failed');self.error(exc)
    def error(self,e): QMessageBox.warning(self,'操作未完成',str(e))
    def menuBar(self):
        # The dedicated menu strip is not a platform-native QMainWindow corner widget.
        return self._menu_bar
    def make_menus(self):
        self.title_strip=QWidget(self); self.title_strip.setObjectName('titleStrip'); self.title_strip.setFixedHeight(32)
        header=QHBoxLayout(self.title_strip);header.setContentsMargins(6,0,0,0);header.setSpacing(3)
        logo=QLabel();logo.setPixmap(QPixmap(str(ASSETS/'prismora_dark.png')).scaled(24,24,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation));logo.setFixedSize(28,30);logo.setToolTip(f'{PRODUCT_NAME} V{VERSION}');header.addWidget(logo)
        self._menu_bar=QMenuBar(self.title_strip);self._menu_bar.setNativeMenuBar(False);self._menu_bar.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Expanding);header.addWidget(self._menu_bar)
        self.title_drag=QWidget(self.title_strip);header.addWidget(self.title_drag,1)
        brand_layout=QHBoxLayout(self.title_drag);brand_layout.setContentsMargins(6,0,6,0)
        self.brand_title=QLabel(f'{PRODUCT_NAME} V{VERSION} | {BUILD}');self.brand_title.setAlignment(Qt.AlignmentFlag.AlignCenter);self.brand_title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents);self.brand_title.setStyleSheet('color: #E8ECF0; font-size: 11px;');self.brand_title.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred);brand_layout.addWidget(self.brand_title)
        self.window_buttons=[]
        for symbol,tip,fn in (('minimize','最小化',self.showMinimized),('maximize','最大化／還原',self.toggle_maximized),('close','關閉',self.close)):
            b=QToolButton(self.title_strip);b.setIcon(QIcon(str(ASSETS/(symbol+'.svg'))));b.setIconSize(QSize(16,16));b.setToolTip(tip);b.setAccessibleName(tip);b.setFixedSize(32,30);b.clicked.connect(fn);header.addWidget(b);self.window_buttons.append(b)
            if symbol=='close':b.setObjectName('windowClose')
        self.setMenuWidget(self.title_strip);self.title_logo=logo
        for obj in (self.title_strip,self.title_drag,logo,self._menu_bar):obj.installEventFilter(self)
        self.commands={}
        # Each command has one QAction; toolbar and context menu reuse it.
        grouped={
            '檔案':[
                ('開啟資料夾',self.choose_folder,'Ctrl+O'),('建立資料夾',self.create_folder,None),('',None,None),
                ('iPhone USB 匯入…',self.import_iphone,None),('SD Card／硬碟資料夾…',self.import_folder,None),('Google Takeout…',self.import_zip,None),('選取匯出',self.export_selected,None),('',None,None),
                ('外部開啟',self.external,None),('在檔案總管開啟',lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder))),None),('',None,None),('結束',self.close,None)],
            '檢視':[
                ('大圖',self.view,'Return'),('上一頁',lambda:self.go(-1),'Alt+Left'),('下一頁',lambda:self.go(1),'Alt+Right'),('上層資料夾',lambda:self.open_folder(self.folder.parent),'Alt+Up'),('下層資料夾',self.enter_child,'Alt+Down'),('重新整理',lambda:self.open_folder(self.folder,False),'F5'),('',None,None),
                ('檢視模式',[('縮圖模式',lambda:self.set_view_mode('icons'),None),('清單模式',lambda:self.set_view_mode('list'),None),('詳細資料',lambda:self.set_view_mode('details'),None)],None),
                ('排序方式',[('檔名遞增',lambda:self.set_sort('name'),None),('檔名遞減',lambda:self.set_sort('name_desc'),None),('修改時間（新到舊）',lambda:self.set_sort('modified'),None)],None),
                ('縮圖放大',lambda:self.slider.setValue(self.slider.value()+16),('Ctrl+=','Ctrl++','Ctrl+Shift+=','Ctrl+Shift++')),('縮圖縮小',lambda:self.slider.setValue(self.slider.value()-16),'Ctrl+-'),('',None,None),
                ('更新照片資訊',self.selection_changed,None),('全螢幕',self.toggle_browser_fullscreen,'Ctrl+Shift+F'),('重置視窗位置',self.recenter_window,'Ctrl+Shift+Home'),
                ('窗格',[('切換資料夾窗格',lambda:self.tree.parentWidget().setVisible(not self.tree.parentWidget().isVisible()),None),('切換照片資訊窗格',lambda:self.info_tabs.parentWidget().setVisible(not self.info_tabs.parentWidget().isVisible()),None)],None)],
            '編輯':[
                ('剪下',self.cut_file_clipboard,'Ctrl+X'),('複製',self.copy_file_clipboard,'Ctrl+C'),('貼上',self.paste_file_clipboard,'Ctrl+V'),('刪除',self.delete_selected,'Delete'),('重新命名',self.rename_selected,'F2'),('復原重新命名',self.undo_rename,None),('',None,None),
                ('複製影像',self.copy_image_clipboard,'Ctrl+Shift+C'),('移動到資料夾',self.move_to_folder,None),('複製路徑',lambda:QApplication.clipboard().setText('\n'.join(map(str,self.selected()))),None),('複製詳細資訊',lambda:QApplication.clipboard().setText('\n\n'.join(t.toPlainText() for t in self.info_pages)),None),('',None,None),
                ('搜尋',lambda:self.search.setFocus(),'F3'),('',None,None),('全選',self.gallery.selectAll,'Ctrl+A'),('選擇所有影像',self.select_images,'Ctrl+I'),('取消選取',self.gallery.clearSelection,None),('反向選取',self.invert_selection,None)],
            '工具':[
                ('批次重新命名',self.rename_batch,None),
                ('影像編輯器',lambda:self.integration.editor(),None),
                ('外部編輯器',[('使用外部編輯器…',self.open_external_editor,None),('新增外部程式…',self.add_external_editor,None),('移除外部程式…',self.remove_external_editor,None)],None),
                ('螢幕擷取',[('區域擷取（選擇螢幕）',self.integration.capture_region,None),('全螢幕擷取（選擇螢幕）',lambda:self.integration.capture(),None),('指定視窗擷取',self.integration.capture_window,None),('指定控制項擷取',self.integration.capture_control,None),('自動捲動長圖擷取',self.integration.capture_scroll,None),('延遲區域擷取',self.integration.capture_delayed,None),('重複上次區域',self.integration.capture_repeat,None)],None),('',None,None),
                ('資料夾備份',self.backup_folder,None),('資料夾同步',[('雙向差異預覽與補充（不刪除、不覆寫）',self.sync,None)],None),('磁碟容量',self.disk_capacity,None),('',None,None),
                ('應用程式密碼鎖',[('設定密碼鎖',self.privacy.settings,None),('立即鎖定',self.privacy.lock,'Ctrl+L')],None)],
            '整理':[
                ('批次改名與歸檔…',self.archive_selected,None),('修改 JPEG 拍攝日期…',self.edit_capture_date,None),('還原整理前的檔名與位置',self.undo_organize,None),('',None,None),
                ('分類',[('全部照片',lambda:self.filter('all'),None),('僅愛心（目前資料夾）',lambda:self.filter('favorite'),None),('我的最愛（全部資料夾）',self.open_favorites,None),('加入愛心',lambda:self.favorite(True),None),('取消愛心',lambda:self.favorite(False),None),('編輯 TAG…',self.tag,None),('評等',self.rating,None)],None),('',None,None),
                ('重複照片檢查',self.find_duplicates,None),('復原重複照片',self.undo_duplicates,None)],
            '說明':[('關於 PRISMORA',self.about,None),('Beta 限制',self.beta_limits,None),('快捷鍵',self.shortcuts,None)]}
        def add_actions(menu,actions):
            for label,fn,key in actions:
                if fn is None:menu.addSeparator();continue
                if isinstance(fn,list):add_actions(menu.addMenu(label),fn);continue
                assert label not in self.commands, f'重複指令：{label}'
                a=QAction(label,self);a.triggered.connect(fn);menu.addAction(a);self.commands[label]=a
                if isinstance(key,tuple):a.setShortcuts([QKeySequence(k) for k in key])
                elif key:a.setShortcut(QKeySequence(key))
        for title,actions in grouped.items():
            add_actions(self.menuBar().addMenu(title),actions)
        toolbar=QToolBar('快速工具列',self);toolbar.setMovable(False);toolbar.setIconSize(QSize(16,16));toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly);self.addToolBar(toolbar)
        for group in ((('上一頁','back'),('下一頁','forward'),('上層資料夾','parent'),('下層資料夾','child')),(('重新整理','refresh'),('開啟資料夾','folder')),(('大圖','view'),),(('批次重新命名','rename'),('批次改名與歸檔…','copy'),('重複照片檢查','search'))):
            if toolbar.actions():toolbar.addSeparator()
            for name,icon in group:
                action=self.commands[name];action.setIcon(QIcon(str(ASSETS/(icon+'.svg'))));action.setToolTip(name);toolbar.addAction(action)
        self.slider.setToolTip('按住 Ctrl 鍵並滾動滑鼠滾輪，即可調整縮圖大小')
    def cut_file_clipboard(self):
        self.copy_file_clipboard(cut=True)
    def move_to_folder(self):
        paths=self.selected()
        if not paths or self.busy:return
        dest=QFileDialog.getExistingDirectory(self,'移動到資料夾',str(self.folder))
        if dest:self.apply_move(paths,Path(dest))
    def apply_move(self,paths,dest):
        from safe_move import move_files
        if self.busy:return False
        if QMessageBox.question(self,'移動檔案',f'移動 {len(paths)} 個檔案至 {dest}？')!=QMessageBox.StandardButton.Yes:return False
        self.close_viewer()
        try:move_files(paths,dest,self.db)
        except Exception as e:self.error(e);return False
        self.open_folder(self.folder,False);return True
    def copy_file_clipboard(self,cut=False):
        if self.tree.hasFocus():
            index=self.tree.currentIndex()
            if index.isValid():self.copy_tree_folder(Path(self.fs.filePath(index)),cut=cut)
            return
        from PySide6.QtCore import QMimeData
        paths=self.selected()
        if not paths:return
        mime=QMimeData();mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths]);
        if cut:mime.setData("application/x-photo-manager-cut",b"1")
        QApplication.clipboard().setMimeData(mime)
    def paste_file_clipboard(self):
        if self.busy:return self.error('請等待目前作業完成')
        if self.tree.hasFocus():
            index=self.tree.currentIndex()
            if index.isValid():self.paste_tree_folder(Path(self.fs.filePath(index)))
            return
        if self.collection:return self.error('請在一般資料夾內貼上')
        mime=QApplication.clipboard().mimeData()
        paths=[Path(u.toLocalFile()) for u in mime.urls() if u.isLocalFile()]
        if not paths:return self.error('剪貼簿沒有本機檔案')
        if mime.hasFormat('application/x-photo-manager-folder-cut'):return self.paste_tree_folder(self.folder)
        if len(paths)==1 and paths[0].is_dir():return self.paste_tree_folder(self.folder)
        if any(not p.is_file() or p.is_symlink() for p in paths):return self.error('目前僅支援一般檔案或單一資料夾複製')
        if mime.hasFormat("application/x-photo-manager-cut"):
            if self.apply_move(paths,self.folder):QApplication.clipboard().clear()
            return
        from clipboard_copy import copy_clipboard_files
        destination=self.folder;paths=tuple(paths)
        if QMessageBox.question(self,'貼上',f'安全複製 {len(paths)} 個檔案至 {destination}？\\n不覆寫、不刪除來源；取消在單檔完成後停止，保留已完成檔案。',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        cancel=threading.Event();progress=[(0,len(paths),None)]
        def report(n,total,path):progress[0]=(n,total,path)
        def finished(result):
            completed,stopped=result
            QMessageBox.information(self,'貼上結果',f'已驗證完成 {len(completed)}/{len(paths)} 個檔案。來源保留。'+('\\n'+stopped if stopped else ''))
            self.open_folder(destination,False)
        self._rename_work(lambda:copy_clipboard_files(paths,destination,self.engine,cancel=cancel,progress=report,protected=(STATE,)),finished,'安全貼上中…',control=(cancel,progress))
    def copy_image_clipboard(self):
        paths=self.selected()
        if len(paths)!=1:return self.error('請選取一張影像')
        try:
            with Image.open(paths[0]) as im:
                im=ImageOps.exif_transpose(im).convert('RGBA');w,h=im.size
                image=QImage(im.tobytes(),w,h,w*4,QImage.Format.Format_RGBA8888).copy()
            QApplication.clipboard().setImage(image)
        except Exception as e:self.error(e)
    def select_images(self):
        old=self.gallery.blockSignals(True)
        try:
            for i in range(self.gallery.count()):
                item=self.gallery.item(i);item.setSelected(Path(item.data(Qt.ItemDataRole.UserRole)).suffix.lower() not in VIDEO)
        finally:self.gallery.blockSignals(old)
        self.sync_detail_selection();self.selection_changed()
    def toggle_browser_fullscreen(self):
        if self.isFullScreen():self.showMaximized()
        else:self.showFullScreen()
    def set_sort(self,mode):
        self.sort_mode=mode
        if self.details_active():self.detail_table.sortByColumn(4 if mode=='modified' else 0,Qt.SortOrder.AscendingOrder if mode=='name' else Qt.SortOrder.DescendingOrder)
        else:self.populate()
    def _screen_work_area(self, point):
        screens=QApplication.screens()
        areas=[s.availableGeometry().getRect() for s in screens]
        if not areas:return None
        screen=QApplication.screenAt(point)
        if screen is not None:return screen.availableGeometry().getRect()
        return areas[nearest_screen((point.x(),point.y()),areas)]
    def _window_minimum(self):
        hint=self.minimumSizeHint();minimum=self.minimumSize()
        return max(1,hint.width(),minimum.width()),max(1,hint.height(),minimum.height())
    def place_startup_window(self):
        self.ensurePolished()
        if self.layout():self.layout().activate()
        area=self._screen_work_area(QCursor.pos())
        if area is not None:self.setGeometry(*fit_window(area,(1400,850),self._window_minimum()))
        logging.info('Window startup screens=%s geometry=%s',[(s.name(),s.availableGeometry().getRect(),s.devicePixelRatio()) for s in QApplication.screens()],self.geometry().getRect())
    def recenter_window(self):
        self._title_drag_state=None
        area=self._screen_work_area(QCursor.pos())
        if area is None:return
        self.showNormal()
        self.setGeometry(*fit_window(area,(1400,850),self._window_minimum()))
        logging.info('Window recentered geometry=%s',self.geometry().getRect())
    def toggle_maximized(self):
        self._title_drag_state=None
        if self.isMaximized():
            self.showNormal()
            area=self._screen_work_area(self.frameGeometry().center())
            if area is not None:self.setGeometry(*fit_window(area,(self.width(),self.height()),self._window_minimum(),(self.x(),self.y())))
        else:self.showMaximized()
    def _start_title_move(self):
        handle=self.windowHandle()
        return bool(handle and handle.startSystemMove())
    def eventFilter(self,obj,event):
        if obj in (getattr(self,'_menu_bar',None),getattr(self,'title_logo',None),getattr(self,'title_strip',None),getattr(self,'title_drag',None)):
            kind=event.type()
            drag=getattr(self,'_title_drag_state',None)
            if kind in (QEvent.Type.MouseButtonPress,QEvent.Type.MouseButtonDblClick) and event.button()==Qt.MouseButton.LeftButton:
                self._title_drag_state=None
                if obj is not self.menuBar() or self.menuBar().actionAt(event.position().toPoint()) is None:
                    if kind==QEvent.Type.MouseButtonDblClick:self.toggle_maximized();return True
                    if self._start_title_move():return True
                    if self.isFullScreen():return True
                    p=event.globalPosition().toPoint();frame=self.frameGeometry()
                    normal=self.normalGeometry() if self.isMaximized() else self.geometry()
                    size=(normal.width(),normal.height()) if normal.isValid() else (1400,850)
                    anchor=((p.x()-frame.x())/max(1,frame.width()),max(0,min(31,p.y()-frame.y())))
                    self._title_drag_state=(p,size,anchor,False)
                    logging.info('Native title move unavailable; manual fallback')
                    return True
            elif drag is not None and kind==QEvent.Type.MouseMove:
                if not event.buttons()&Qt.MouseButton.LeftButton:
                    self._title_drag_state=None
                else:
                    p=event.globalPosition().toPoint();start,size,anchor,moving=drag
                    if not moving and (p-start).manhattanLength()<QApplication.startDragDistance():return True
                    area=self._screen_work_area(p)
                    if area is not None:
                        if self.isMaximized():self.showNormal()
                        self.setGeometry(*drag_window(area,(p.x(),p.y()),size,anchor,self._window_minimum()))
                        self._title_drag_state=(start,size,anchor,True)
                    return True
            elif drag is not None and kind in (QEvent.Type.MouseButtonRelease,QEvent.Type.UngrabMouse,QEvent.Type.WindowDeactivate,QEvent.Type.Hide):
                self._title_drag_state=None
                if kind==QEvent.Type.MouseButtonRelease:return True
        return super().eventFilter(obj,event)
    def enter_child(self):
        idx=self.tree.currentIndex()
        if not idx.isValid():return self.error('請先選取子資料夾')
        p=Path(self.fs.filePath(idx))
        if p.parent==self.folder and p.is_dir():self.open_folder(p);return
        try: children=sorted(x.name for x in self.folder.iterdir() if x.is_dir() and not x.is_symlink() and not in_recovery(x))
        except OSError as e:return self.error(e)
        if not children:return self.error('目前資料夾沒有子資料夾')
        name,ok=QInputDialog.getItem(self,'下層資料夾','選擇子資料夾',children,0,False)
        if ok:self.open_folder(self.folder/name)
    def invert_selection(self):
        self.gallery.blockSignals(True)
        try:
            for i in range(self.gallery.count()):
                item=self.gallery.item(i);item.setSelected(not item.isSelected())
        finally:self.gallery.blockSignals(False)
        self.sync_detail_selection();self.selection_changed()
    def folder_context(self,pos):
        if self.busy or self.lock_manager.state.locked:return
        index=self.tree.indexAt(pos)
        if not index.isValid():return
        path=Path(self.fs.filePath(index));menu=self.make_folder_context_menu(path)
        try:menu.exec(self.tree.viewport().mapToGlobal(pos))
        finally:menu.deleteLater()
    def make_folder_context_menu(self,path):
        # Folder targets are captured from the clicked tree row, not the gallery.
        menu=QMenu(self)
        try:path=checked_folder(path,protected=(STATE,))
        except Exception:return menu
        groups=[(('開啟',lambda:self.open_tree_folder(path)),('新增子資料夾…',lambda:self.create_folder_at(path)),('搜尋此資料夾…',lambda:self.search_folder(path))),
                (('在檔案總管開啟',lambda:self.reveal_folder(path)),('複製路徑',lambda:self.copy_folder_path(path))),
                (('剪下',lambda:self.copy_tree_folder(path,cut=True)),('複製',lambda:self.copy_tree_folder(path)),('貼上',lambda:self.paste_tree_folder(path)),('重新命名…',lambda:self.rename_tree_folder(path)),('移至資源回收筒…',lambda:self.recycle_tree_folder(path))),
                (('加入常用資料夾',lambda:self.add_common_folder(path)),('常用資料夾…',lambda:self.choose_common_folder()),('移除常用資料夾…',lambda:self.choose_common_folder(remove=True)),('還原資料夾索引…',lambda:self.restore_folder_index())),
                (('內容…',lambda:self.folder_properties(path)),)]
        for group in groups:
            if menu.actions():menu.addSeparator()
            for label,fn in group:
                action=menu.addAction(label);action.triggered.connect(fn);action.setEnabled(not self.busy and not self.lock_manager.state.locked and (label!='貼上' or self.folder_clipboard_source() is not None))
        return menu
    def copy_tree_folder(self,path,cut=False):
        from PySide6.QtCore import QMimeData
        try:
            p=self.folder_target(path)
            if p==p.parent or p in STATE.resolve().parents:raise ValueError('不可複製磁碟根目錄或包含軟體內部資料的資料夾')
            mime=QMimeData();mime.setUrls([QUrl.fromLocalFile(str(p))])
            self.folder_cut_token=None
            if cut:
                import uuid
                from folder_actions import _folder_identity
                token=uuid.uuid4().hex.encode('ascii')
                self.folder_cut_token=(token,p,_folder_identity(p),_folder_identity(p.parent))
                mime.setData('application/x-photo-manager-folder-cut',token)
            QApplication.clipboard().setMimeData(mime)
        except Exception as e:self.error(e)
    def folder_clipboard_source(self):
        mime=QApplication.clipboard().mimeData()
        if mime is None:return None
        if mime.hasFormat('application/x-photo-manager-folder-cut'):
            token=getattr(self,'folder_cut_token',None)
            if token is None or bytes(mime.data('application/x-photo-manager-folder-cut'))!=token[0]:return None
            from folder_actions import _folder_identity
            try:
                p=checked_folder(token[1],protected=(STATE,))
                urls=mime.urls()
                if len(urls)==1 and urls[0].isLocalFile() and Path(urls[0].toLocalFile())==p and _folder_identity(p)==token[2] and _folder_identity(p.parent)==token[3]:return p
            except Exception:pass
            return None
        if mime.hasFormat('application/x-photo-manager-cut'):return None
        # Do not interpret a Windows Explorer move request as a copy.
        for fmt in mime.formats():
            if 'preferreddropeffect' in fmt.casefold() and int.from_bytes(bytes(mime.data(fmt))[:4],'little') & 2:return None
        urls=mime.urls()
        if len(urls)!=1 or not urls[0].isLocalFile():return None
        p=Path(urls[0].toLocalFile())
        return p if p.is_dir() and not p.is_symlink() else None
    def paste_tree_folder(self,path):
        try:
            dst=self.folder_target(path);src=self.folder_clipboard_source()
            if src is None:raise ValueError('剪貼簿沒有可操作的單一資料夾')
            mime=QApplication.clipboard().mimeData()
            if mime.hasFormat('application/x-photo-manager-folder-cut'):
                from folder_move_dev13 import plan_folder_move
                plan=plan_folder_move(src,dst,protected=(STATE,))
                token=self.folder_cut_token
                if plan.source_id!=token[2] or plan.source_parent_id!=token[3]:raise ValueError('剪下來源已變更')
                return self.run_folder_move(plan,token=token)
            plan=plan_folder_copy(src,dst,protected=(STATE,))
        except Exception as e:return self.error(e)
        if QMessageBox.question(self,'貼上資料夾',f'來源：{plan.source}\n目的：{plan.target}\n\n保留原檔與子資料夾，不覆寫既有資料。取消或失敗時保留已完成的副本。',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        cancel=threading.Event();progress=[(0,0,None)]
        def report(n,total,file):progress[0]=(n,total,file)
        def done(value):
            target,result=value
            msg=f'目的：{target}\n已複製：{result.copied:,}\n相同略過：{result.identical:,}\n失敗：{len(result.errors):,}'
            if result.stopped:msg+='\n'+result.stopped
            if result.errors:msg+='\n'+'\n'.join(f'{p}：{reason}' for p,reason in result.errors[:10])
            if result.stopped or result.errors:msg+='\n部分副本已保留；來源不變。'
            QMessageBox.information(self,'資料夾複製結果',msg)
            if not result.stopped and not result.errors:self.open_folder(target)
        self._rename_work(lambda:execute_folder_copy(plan,protected=(STATE,),cancel=cancel,progress=report),done,'資料夾複製中…',control=(cancel,progress))
    def rename_tree_folder(self,path):
        from folder_move_dev13 import plan_folder_move
        try:
            p=self.folder_target(path)
            name,ok=QInputDialog.getText(self,'重新命名資料夾','新資料夾名稱',text=p.name)
            if not ok or name==p.name:return
            plan=plan_folder_move(p,p.parent,name,protected=(STATE,))
        except Exception as exc:return self.error(exc)
        self.run_folder_move(plan)

    def run_folder_move(self,plan,token=None):
        from folder_move_dev13 import execute_folder_move,_read_intent
        if self.busy or self.lock_manager.state.locked:return
        prompt=f'來源：{plan.source}'+chr(10)+f'目的：{plan.target}'+chr(10)+'同磁碟移動，保留索引，不覆寫。'
        if QMessageBox.question(self,'移動／重新命名資料夾',prompt,QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        cancel=threading.Event();progress=[(0,0,None)]
        self.close_viewer()
        self.media_epoch+=1;self.detail_epoch+=1;self.selection_epoch+=1
        self.pending.clear();self.detail_pending=None;self.media_pool.clear();self.video_thumb.cancel()
        def work():
            if not self.media_pool.waitForDone(15000):raise OSError('影像讀取尚未停止，未移動資料夾')
            with CatalogDatabase(STATE/'catalog.sqlite') as db:
                return execute_folder_move(plan,db,protected=(STATE,),cancel=cancel)
        def finished(target):
            if token is not None and getattr(self,'folder_cut_token',None)==token:
                mime=QApplication.clipboard().mimeData()
                if mime is not None and bytes(mime.data('application/x-photo-manager-folder-cut'))==token[0]:QApplication.clipboard().clear()
                self.folder_cut_token=None
            def remap(p):
                return target/p.relative_to(plan.source) if p==plan.source or plan.source in p.parents else p
            self.hist=[remap(Path(p)) for p in self.hist]
            self.open_folder(target)
        def failed():
            try:pending=_read_intent(self.db) is not None
            except Exception:pending=True
            if pending:
                self.setEnabled(False)
                QMessageBox.critical(self,'需要安全復原','資料夾操作尚未完成。程式將關閉；重新開啟時先核對及復原，請勿手動搬移來源或目的。')
                QTimer.singleShot(0,self.close)
        self._rename_work(work,finished,'資料夾移動中…',control=(cancel,progress),failed=failed)

    def add_common_folder(self,path):
        from common_folders import add_folder
        try:
            p=self.folder_target(path)
            add_folder(self.db,p,protected=(STATE,))
            self.statusBar().showMessage(f'已加入常用資料夾：{p}',3000)
        except Exception as exc:self.error(exc)

    def choose_common_folder(self,remove=False):
        from common_folders import list_folders,remove_folder,open_folder
        if self.busy or self.lock_manager.state.locked:return
        try:
            choices=list_folders(self.db)
            if not choices:
                self.statusBar().showMessage('尚無常用資料夾',3000)
                return
            title='移除常用資料夾紀錄' if remove else '開啟常用資料夾'
            path,ok=QInputDialog.getItem(self,title,'資料夾',choices,0,False)
            if not ok:return
            if remove:
                remove_folder(self.db,path)
                self.statusBar().showMessage('已移除捷徑，原始資料夾未變更',3000)
            else:self.open_folder(open_folder(self.db,path,protected=(STATE,)))
        except Exception as exc:self.error(exc)

    def recycle_tree_folder(self,path):
        from folder_recycle import plan_folder_recycle
        from indexed_folder_recycle import recycle_indexed_folder
        try:
            plan=plan_folder_recycle(self.folder_target(path),protected=(STATE,))
            if os.name!='nt':raise OSError('僅支援 Windows 資源回收筒')
        except Exception as exc:return self.error(exc)
        msg='將整個資料夾移至 Windows 資源回收筒？'+chr(10)+str(plan.source)+chr(10)+'照片索引將封存；若需還原，先從 Windows 回收筒還原資料夾至原位置，再還原索引。永不永久刪除。'
        if QMessageBox.question(self,'資料夾資源回收',msg,QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        cancel=threading.Event();progress=[(0,0,None)]
        self.close_viewer();self.selection_epoch+=1;self.media_epoch+=1;self.detail_epoch+=1
        self.pending.clear();self.detail_pending=None;self.media_pool.clear();self.video_thumb.cancel()
        def work():
            if not self.media_pool.waitForDone(15000):raise OSError('影像讀取尚未停止，未回收')
            with CatalogDatabase(STATE/'catalog.sqlite') as db:
                return recycle_indexed_folder(plan,db,protected=(STATE,),cancel=cancel)
        def finished(result):
            source,token=result
            self.hist=[p for p in self.hist if Path(p)!=source and source not in Path(p).parents]
            self.hidx=len(self.hist)-1
            self.open_folder(source.parent)
            self.statusBar().showMessage('已移至資源回收筒：'+str(source),8000)
        self._rename_work(work,finished,'正在回收資料夾…',control=(cancel,progress),failed=self.folder_recycle_failed)

    def folder_recycle_failed(self):
        from indexed_folder_recycle import list_archives
        try:pending=list_archives(self.db,pending_only=True)
        except Exception:pending=True
        if not pending:
            self.selection_changed();return
        # _rename_work has ended. Disable all commands, then require
        # restart reconciliation before any more catalog/file writes.
        self.setEnabled(False)
        QMessageBox.critical(self,'索引安全保護','有未結案資料夾封存，請重新開啟程式完成核對。請勿手動覆寫來源。')
        QTimer.singleShot(0,self.close)

    def restore_folder_index(self):
        from indexed_folder_recycle import list_archives
        from folder_catalog_archive import restore_archive
        if self.busy or self.lock_manager.state.locked:return
        try:
            records=list_archives(self.db)
            if not records:
                self.statusBar().showMessage('沒有待還原的資料夾索引',3000);return
            labels=[r['source']+' | '+r['state']+' | '+r['token'] for r in records]
            selected,ok=QInputDialog.getItem(self,'還原資料夾索引','先在 Windows 資源回收筒還原原資料夾至原位置，再選擇索引。',labels,0,False)
            if not ok:return
            token=records[labels.index(selected)]['token']
        except Exception as exc:return self.error(exc)
        cancel=threading.Event();progress=[(0,0,None)]
        def work():
            with CatalogDatabase(STATE/'catalog.sqlite') as db:
                return restore_archive(db,token,protected=(STATE,),cancel=cancel)
        self._rename_work(work,lambda p:(self.open_folder(p),self.statusBar().showMessage('已還原索引',5000)),'驗證並還原資料夾索引…',control=(cancel,progress))

    def folder_target(self,path):
        if self.busy or self.lock_manager.state.locked:raise ValueError('目前無法操作資料夾')
        return checked_folder(path,protected=(STATE,))
    def open_tree_folder(self,path):
        try:self.open_folder(self.folder_target(path))
        except Exception as e:self.error(e)
    def reveal_folder(self,path):
        try:
            p=self.folder_target(path)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(p))):raise OSError('無法開啟資料夾')
        except Exception as e:self.error(e)
    def copy_folder_path(self,path):
        try:QApplication.clipboard().setText(str(self.folder_target(path)))
        except Exception as e:self.error(e)
    def search_folder(self,path):
        try:p=self.folder_target(path)
        except Exception as e:return self.error(e)
        if p in STATE.resolve().parents:return self.error('此資料夾包含軟體內部資料，請選擇一般照片資料夾')
        term,ok=QInputDialog.getText(self,'搜尋此資料夾','檔名／TAG（包含子資料夾）')
        if not ok:return
        # Set controls without triggering two scans or populating the old folder.
        r=self.recursive.blockSignals(True);t=self.search.blockSignals(True)
        try:self.recursive.setChecked(True);self.search.setText(term)
        finally:self.recursive.blockSignals(r);self.search.blockSignals(t)
        self.open_folder(p)
    def folder_properties(self,path):
        try:p=self.folder_target(path)
        except Exception as e:return self.error(e)
        cancel=threading.Event();progress=[(0,0,None)]
        def report(n,total,file):progress[0]=(n,total,file)
        def done(value):
            if not cancel.is_set():QMessageBox.information(self,'資料夾內容',f'路徑：{p}\n可掃描一般檔案：{value[0]:,} 個\n容量：{value[1]:,} bytes（{value[1]/1048576:,.1f} MiB）\n不包含連結及復原區。')
        self._rename_work(lambda:folder_contents(p,protected=(STATE,),cancel=cancel,progress=report),done,'統計資料夾…',control=(cancel,progress))
    def create_folder(self):
        if self.collection:return self.error('請返回資料夾再建立子資料夾。')
        self.create_folder_at(self.folder)
    def create_folder_at(self,path):
        try:p=self.folder_target(path)
        except Exception as e:return self.error(e)
        name,ok=QInputDialog.getText(self,'建立資料夾','資料夾名稱')
        if not ok:return
        try:
            target=create_child(p,name,protected=(STATE,))
            self.open_folder(target)
        except Exception as e:self.error(e)
    def disk_capacity(self):
        import shutil
        d=shutil.disk_usage(self.folder);QMessageBox.information(self,'磁碟容量',f'總容量 {d.total/2**30:.2f} GiB\n可用 {d.free/2**30:.2f} GiB')
    def shortcuts(self):QMessageBox.information(self,'快捷鍵','Ctrl+O 開啟資料夾\nF5 重新整理\nF2 重新命名\nCtrl+A 全選縮圖\nCtrl+= / Ctrl++ 放大縮圖\nCtrl+- 縮小縮圖\nCtrl+滾輪 縮圖大小\n大圖：滾輪縮放、拖曳、左右鍵、F11 全螢幕、ESC 返回')
    def about(self): create_about(self).exec()
    def beta_limits(self): QMessageBox.information(self,'V'+VERSION,'自動 SHA256 重複檔案檢查（資源回收筒）、命名規則範本、縮圖快取。同磁碟整理採原生移動及復原紀錄；跨磁碟保留驗證後的復原原檔，無永久刪除。影片內部播放需 Windows 支援的編碼；iPhone USB 直接匯入為待實機驗證功能：需手機解鎖、信任及 Windows 能辨識；保留原始檔。JPEG 拍攝日期可經確認後原地修改；尚待 Windows 實機完整驗收。')
    def choose_folder(self):
        p=QFileDialog.getExistingDirectory(self,'開啟資料夾',str(self.folder));
        if p:self.open_folder(Path(p))
    def open_folder(self,p,history=True):
        try:
            if not p.is_dir(): return self.error('資料夾不存在或無法存取')
        except PermissionError:return self.error('資料夾無法存取')
        if in_recovery(p):return self.error('復原區請透過復原整理功能管理')
        self._leave_catalog_search()
        self.collection=False; self.filter_mode='all'; self.folder=p.absolute(); self.address.setText(str(self.folder)); self.generation+=1; g=self.generation; self.paths=[]; self.thumbs.clear(); self.pending.clear(); self.gallery.clear();self.gallery.clear_thumbnail_refs();self.file_stats={};self.refresh_details(clear_metadata=True); self.count.setText('掃描中…')
        if history:
            self.hist=self.hist[:self.hidx+1]+[self.folder]; self.hidx=len(self.hist)-1
        folder=self.folder; recursive=self.recursive.isChecked()
        self.count.setToolTip('')
        def scan():
            stats={};skipped=[];paths=scan_files(folder,recursive,stat_cache=stats,skipped=skipped);return paths,stats,skipped
        def finish(v):
            if g!=self.generation:return
            self.paths,self.file_stats,skipped=v;self.rebuild_extensions();self.populate()
            if skipped:
                for path in skipped:logging.warning('Browse access denied: %s',path)
                message=f'瀏覽結果不完整：已略過 {len(skipped):,} 個無法存取的項目'
                self.count.setToolTip(message);self.statusBar().showMessage(message,15000)
        def failed(e):
            if g==self.generation:
                self.count.setText('掃描未完成');self.error(e)
        self.work(scan,finish,failed)
    def rebuild_extensions(self):
        self.extension_menu.clear()
        self.extension_actions=[]
        def add_check(label):
            action=QWidgetAction(self.extension_menu)
            check=QCheckBox(label,self.extension_menu)
            check.setChecked(True)
            action.setDefaultWidget(check)
            self.extension_menu.addAction(action)
            return check
        self.extension_all=add_check('全選')
        self.extension_menu.addSeparator()
        for ext in sorted(MEDIA):
            check=add_check(ext.upper())
            self.extension_actions.append((ext,check))
            check.toggled.connect(self.update_extensions)
        def toggle_all(on):
            for _,check in self.extension_actions:
                old=check.blockSignals(True)
                check.setChecked(on)
                check.blockSignals(old)
            self.update_extensions()
        self.extension_all.toggled.connect(toggle_all)
        self.ext_filter=set(MEDIA)
    def update_extensions(self,*_):
        self.ext_filter={ext for ext,check in self.extension_actions if check.isChecked()}
        old=self.extension_all.blockSignals(True)
        self.extension_all.setChecked(self.ext_filter==MEDIA)
        self.extension_all.blockSignals(old)
        self.populate()
    def _refresh_deleted_paths(self,paths):
        removed={str(p) for p in paths}
        if not removed:return
        import time
        started=time.perf_counter()
        self.selection_epoch+=1
        self.paths=[p for p in self.paths if str(p) not in removed]
        for key in removed:
            self.thumbs.pop(key,None);getattr(self.gallery,'thumbnail_refs',{}).pop(key,None);self.pending.discard(key);self.file_stats.pop(key,None)
        old_block=self.gallery.blockSignals(True);self.gallery.setUpdatesEnabled(False)
        try:
            current=self.gallery.currentRow()
            # Remove contiguous ranges once instead of one model mutation per row.
            # Qt updates persistent thumbnail indexes as each range is removed.
            model=self.gallery.model()
            ranges=removal_ranges((self.gallery.item(i).data(Qt.ItemDataRole.UserRole)
                                   for i in range(self.gallery.count())),removed)
            for first,count in ranges:
                if not model.removeRows(first,count):
                    # QListWidget's known single-item fallback; never rescan disk.
                    for i in range(first+count-1,first-1,-1):self.gallery.takeItem(i)
            if self.gallery.count() and not self.gallery.selectedItems():
                self.gallery.setCurrentRow(max(0,min(current,self.gallery.count()-1)))
        finally:
            self.gallery.setUpdatesEnabled(True);self.gallery.blockSignals(old_block)
        # Refresh the one selected preview only, never rescan the folder.
        self.refresh_details(clear_metadata=True);self.selection_changed()
        logging.info('Recycle UI refresh: %d paths, %d row ranges, %.3fs',len(removed),len(ranges),time.perf_counter()-started)
    def delete_selected(self):
        if self.tree.hasFocus():
            idx=self.tree.currentIndex()
            if idx.isValid():self.recycle_tree_folder(Path(self.fs.filePath(idx)))
            return
        if self.busy:return self.error('已有操作正在執行')
        if os.name!='nt':return self.error('此功能僅支援 Windows 資源回收筒')
        paths=self.selected()
        if not paths:return self.error('請先選取檔案')
        if QMessageBox.question(self,'移至資源回收筒',f'確定將 {len(paths)} 個檔案移至資源回收筒？',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        from recycle_backend import recycle_only
        self._delete_paths(paths,recycle_only)
    def _quiesce_recycle_readers(self):
        # Invalidate late thumbnail/metadata callbacks before native recycle.
        self.close_viewer()
        self.selection_timer.stop();self.selection_epoch+=1;self.media_epoch+=1
        self.pending.clear();self.detail_pending=None;self.detail_epoch+=1;self.detail_cursor=0;self.media_pool.clear();self.video_thumb.cancel()
        self.preview_label.clear()
        for page in self.info_pages:page.clear()
    def _delete_paths(self,paths,trash):
        if self.busy:return self.error('已有操作正在執行')
        paths=tuple(paths)
        self._quiesce_recycle_readers()
        # Do not recycle while our own decoders are holding the selected files.
        # Wait in the operation worker, not in the GUI event loop; no AV bypass.
        def recycle_when_idle():
            import time
            started=time.perf_counter()
            logging.info('Recycle requested: %d files; waiting for active media readers',len(paths))
            if not self.media_pool.waitForDone(15000):raise OSError('影像讀取尚未停止，未移除任何檔案；請稍後重試。')
            logging.info('Recycle media wait: %.3fs',time.perf_counter()-started)
            if cancel.is_set():return [],[(p,'已取消，未處理') for p in paths]
            result=recycle_files(paths,trash,cancel=cancel,progress=update,preflight_progress=preflight)
            logging.info('Recycle completed: %d success, %d errors',len(result[0]),len(result[1]))
            return result
        def finished(result):
            moved,errors=result
            self._refresh_deleted_paths(moved)
            if not moved:self.selection_changed()
            self.statusBar().showMessage(f'已移至回收筒：{len(moved)}；未成功（含取消）：{len(errors)}',8000)
            if errors:self.error('\n'.join(f'{p}: {e}' for p,e in errors[:20]))
        cancel=threading.Event()
        progress=[('等待影像讀取停止',0,0,None)]
        def preflight(n,total,path):progress[0]=('檢查檔案身分',n,total,path)
        def update(n,total,path):progress[0]=('正在移至資源回收筒',n,total,path)
        self._rename_work(recycle_when_idle,finished,'正在移至資源回收筒…',control=(cancel,progress),failed=self.selection_changed)
    def go(self,d):
        i=self.hidx+d
        if 0<=i<len(self.hist):self.hidx=i;self.open_folder(self.hist[i],False)
    def open_favorites(self):
        self._leave_catalog_search()
        self.collection=True;self.filter_mode='favorite';self.generation+=1;g=self.generation;self.paths=[];self.thumbs.clear();self.pending.clear();self.gallery.clear();self.gallery.clear_thumbnail_refs();self.file_stats={};self.refresh_details(clear_metadata=True);self.address.setText(str(self.folder));self.count.setText('讀取我的最愛…')
        records=self.db.search_photos(favorite_only=True)
        def scan():
            paths=[];stats={}
            for r in records:
                p=Path(r['file_path'])
                try:
                    if p.is_symlink() or in_recovery(p) or not p.is_file():continue
                    st=p.stat();stats[str(p)]=(st.st_size,st.st_mtime);paths.append(p)
                except OSError:continue
            return sorted(paths,key=lambda p:(p.name.casefold(),str(p).casefold())),stats
        def finish(value):
            if g==self.generation:
                paths,self.file_stats=value;self.paths=paths;self.rebuild_extensions();self.populate();self.count.setText(f'我的最愛｜{len(paths)} 個可讀取檔案；{len(records)-len(paths)} 個離線或不存在（保留愛心紀錄）')
        self.work(scan,finish)
    def _leave_catalog_search(self):
        self.search_timer.stop()
        if self.catalog_cancel is not None:self.catalog_cancel.set()
        self.catalog_search=False;self.catalog_unavailable=0;self.catalog_button.setChecked(False)
        self.search.setPlaceholderText('搜尋目前資料夾：檔名／TAG')
    def _toggle_catalog_search(self,checked):
        if not checked:
            self.open_folder(self.folder,False)
            # If the original directory is now offline, keep the mode truthful.
            if self.catalog_search:self.catalog_button.setChecked(True)
            return
        self.catalog_search=True;self.search.setPlaceholderText('搜尋全庫已建立的 TAG')
        self._search_changed();self._search_submit()
    def _search_changed(self,*_):
        if not self.catalog_search:
            self.populate();return
        # Immediately invalidate old results so no stale selection can be edited.
        if self.catalog_cancel is not None:self.catalog_cancel.set()
        self.generation+=1;self.collection=True;self.filter_mode='all';self.catalog_unavailable=0
        self.paths=[];self.file_stats={};self.pending.clear();self.thumbs.clear();self.gallery.clear();self.gallery.clear_thumbnail_refs();self.refresh_details(clear_metadata=True)
        self.selection_timer.stop();self.selection_epoch+=1;self.preview_label.clear()
        for page in self.info_pages:page.clear()
        self.count.setToolTip('');self.count.setText('全庫 TAG 搜尋中…' if search_text(self.search.text()) else '請輸入 TAG 名稱')
        self.search_timer.start()
    def _search_submit(self):
        if self.catalog_search:
            if self.search_timer.isActive():self.search_timer.stop();self._run_catalog_search()
        else:self.populate()
    def _run_catalog_search(self):
        term=search_text(self.search.text())
        if not self.catalog_search or not term:return
        g=self.generation;cancel=threading.Event();self.catalog_cancel=cancel
        db_path=self.db.db_path
        def finish(value):
            if not self.catalog_search or g!=self.generation or cancel.is_set():return
            self.paths,self.file_stats,self.catalog_unavailable=value;self.rebuild_extensions();self.populate()
        def failed(e):
            if self.catalog_search and g==self.generation and not cancel.is_set():
                self.count.setText('全庫 TAG 搜尋失敗');self.error(e)
        self.work(lambda:scan_tag_catalog(db_path,term,MEDIA,STATE,cancel),finish,failed)
    def _result_count(self,selected=None):
        scope='全庫 TAG' if self.catalog_search else ('我的最愛' if self.collection else '目前資料夾'+('及子資料夾' if self.recursive.isChecked() else ''))
        term=search_text(self.search.text())
        label=f'{scope}｜{self.gallery.count():,} 個'+('符合搜尋的檔案' if term else '媒體檔案')
        if term and not self.gallery.count():label+='（無符合結果）'
        if self.catalog_search and self.catalog_unavailable:label+=f'｜{self.catalog_unavailable:,} 個離線或不可讀'
        if selected is not None:label+=f'｜已選取 {selected:,} 個'
        self.count.setText(label+'｜Ctrl + 滾輪縮放')
    def filter(self,x):
        if self.collection and x=='all':self.open_folder(self.folder,False);return
        self.filter_mode=x;self.populate()
    def populate(self,*_):
        term=search_text(self.search.text())
        # One catalogue query per filter, rather than one lookup per visible file.
        try:
            tagged=matching_keys(self.db.conn,term) if term else set()
            favorites=favorite_paths(self.db.conn) if self.filter_mode=='favorite' else None
        except Exception as e:
            logging.exception('Search query failed');self.count.setText('搜尋失敗');return self.error(e)
        # A rename changes keys, not image content. Retain bounded
        # existing icons and rebind them to the new model indexes.
        cached=dict(list(self.thumbs.items())[-self.gallery.THUMB_LIMIT:])
        self.gallery.setUpdatesEnabled(False)
        try:
            self.gallery.clear()
            self.thumbs={};self.gallery.clear_thumbnail_refs()
            from PySide6.QtCore import QPersistentModelIndex
            mode=getattr(self,'sort_mode','name')
            def modified(p):return self.file_stats.get(str(p),(0,0))[1]
            ordered=sorted(self.paths,key=modified if mode=='modified' else lambda p:p.name.casefold(),reverse=mode in ('modified','name_desc'))
            # Gallery paths are enumerated names or resolved catalogue rows.
            # Resolve each parent once per refresh; no stale global path cache.
            search_parents={}
            for p in ordered:
                if self.ext_filter is not None and p.suffix.lower() not in self.ext_filter:continue
                if favorites is not None and path_key(p,scanned_parents=search_parents) not in favorites:continue
                if self.catalog_search and (not term or path_key(p,scanned_parents=search_parents) not in tagged):continue
                if not self.catalog_search and not file_matches(p,term,tagged,scanned_parents=search_parents):continue
                item=QListWidgetItem(p.name); item.setData(Qt.ItemDataRole.UserRole,str(p)); item.setToolTip(str(p));icon=cached.get(str(p))
                self.gallery.addItem(item)
                if icon is not None:
                    self.gallery.remember_thumbnail(str(p),icon,QPersistentModelIndex(self.gallery.indexFromItem(item)),self.thumbs)
                elif p.suffix.lower() in VIDEO:item.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay))
        finally:self.gallery.setUpdatesEnabled(True)
        self.refresh_details();self._result_count()
    def details_active(self):return self.browser_stack.currentWidget() is self.detail_table
    def set_view_mode(self,mode):
        if self.busy:return
        if mode=='details':
            self.browser_stack.setCurrentWidget(self.detail_table);self.slider.setEnabled(False);self.refresh_details();self.detail_table.setFocus()
        else:
            self.browser_stack.setCurrentWidget(self.gallery);self.slider.setEnabled(True);self.gallery.setViewMode(QListWidget.ViewMode.IconMode if mode=='icons' else QListWidget.ViewMode.ListMode);self.gallery.setFocus()
    def refresh_details(self,clear_metadata=False):
        self.detail_epoch+=1;self.detail_cursor=0;self.detail_pending=None
        if not self.details_active() and not clear_metadata:return
        self.detail_sync=True
        try:
            paths=[self.gallery.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.gallery.count())] if self.details_active() else []
            self.detail_model.reset_rows(paths,self.file_stats,clear_metadata=clear_metadata)
            header=self.detail_table.horizontalHeader();column=header.sortIndicatorSection();self.detail_full_sort=column in (3,5)
            self.detail_proxy.sort(column,header.sortIndicatorOrder())
        finally:self.detail_sync=False
        self.sync_detail_selection()
    def sync_detail_selection(self):
        if self.detail_sync or not self.details_active():return
        self.detail_sync=True
        try:
            rows=[self.detail_proxy.mapFromSource(self.detail_model.index(i.row(),0)).row() for i in self.gallery.selectionModel().selectedRows(0)]
            select_rows(self.detail_table,[r for r in rows if r>=0])
        finally:self.detail_sync=False
    def detail_selection_changed(self,*_):
        if self.detail_sync or not self.details_active():return
        self.detail_sync=True
        try:
            rows=[self.detail_proxy.mapToSource(i).row() for i in self.detail_table.selectionModel().selectedRows(0)]
            select_rows(self.gallery,[r for r in rows if r>=0])
        finally:self.detail_sync=False
        self.schedule_selection()
    def detail_context(self,pos):
        if self.busy:return
        idx=self.detail_table.indexAt(pos)
        if idx.isValid() and not self.detail_table.selectionModel().isRowSelected(idx.row(),QModelIndex()):self.detail_table.selectRow(idx.row())
        m=self.make_context_menu()
        try:m.exec(self.detail_table.viewport().mapToGlobal(pos))
        finally:m.deleteLater()
    def detail_sort_requested(self,column,order):
        self.detail_full_sort=column in (3,5);self.detail_cursor=0
    def queue_detail_metadata(self):
        if self.busy or self.detail_pending is not None or not self.detail_model.paths:return
        model=self.detail_model;proxy=self.detail_proxy;table=self.detail_table
        first=max(0,table.rowAt(0));last=table.rowAt(max(0,table.viewport().height()-1))
        if last<0:last=min(proxy.rowCount()-1,first+30)
        missing=[proxy.index(r,0).data(Qt.ItemDataRole.UserRole) for r in range(first,last+1) if proxy.index(r,0).isValid()]
        batch=[p for p in missing if p not in model.metadata][:16]
        if not batch and self.detail_full_sort:
            # Full metadata sorting is an explicit request. Read bounded batches on a worker.
            while self.detail_cursor<len(model.paths) and len(batch)<32:
                p=model.paths[self.detail_cursor];self.detail_cursor+=1
                if p not in model.metadata:batch.append(p)
            if not batch:
                self.detail_full_sort=False;self.detail_sync=True
                try:
                    header=table.horizontalHeader();proxy.invalidate();proxy.sort(header.sortIndicatorSection(),header.sortIndicatorOrder())
                finally:self.detail_sync=False
                self.sync_detail_selection();return
        if not batch:return
        epoch=self.detail_epoch;media_epoch=self.media_epoch;token=object();self.detail_pending=token
        def task():
            result={}
            for p in batch:
                try:
                    m=read_metadata(Path(p));result[p]={'capture_date':m.capture_date,'width':m.width,'height':m.height}
                except Exception:result[p]={}
            return result
        def done(values):
            if self.detail_pending is not token:return
            self.detail_pending=None
            if epoch==self.detail_epoch and media_epoch==self.media_epoch:model.put_metadata(values)
        self.work(task,done,lambda _:done({p:{} for p in batch}),self.media_pool)
    def set_zoom(self,n): self.thumb_size=n; self.gallery.setIconSize(QSize(n,n)); self.gallery.setGridSize(QSize(n+12,n+27))
    def queue_thumbs(self):
        if self.details_active():self.queue_detail_metadata();return
        if self.busy or getattr(self,'renaming',False) or not self.gallery.count() or len(self.pending)>=8:return
        g=self.generation;epoch=self.media_epoch; vp=self.gallery.viewport().rect(); count=0
        # Find visible candidates from viewport, avoiding whole-library decoding.
        from PySide6.QtCore import QPersistentModelIndex
        for i in range(self.gallery.visible_start(vp.top()),self.gallery.count()):
            if len(self.pending)>=8:break
            item=self.gallery.item(i); rect=self.gallery.visualItemRect(item)
            if rect.top()>vp.bottom()+self.thumb_size:break
            if not rect.intersects(vp):continue
            p=item.data(Qt.ItemDataRole.UserRole)
            if p in self.thumbs:
                self.gallery.touch_thumbnail(p);continue
            if p in self.pending:continue
            self.pending.add(p); count+=1
            persistent=QPersistentModelIndex(self.gallery.indexFromItem(item))
            def finished(img,p=p,g=g,epoch=epoch,persistent=persistent):
                if g!=self.generation or epoch!=self.media_epoch or p not in self.pending:return
                self.pending.discard(p); icon=QIcon(QPixmap.fromImage(img)) if img is not None and not img.isNull() else (self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay) if Path(p).suffix.lower() in VIDEO else QIcon())
                self.gallery.remember_thumbnail(p,icon,persistent,self.thumbs)
            if Path(p).suffix.lower() in VIDEO:
                if not self.video_thumb.request(Path(p),finished):self.pending.discard(p)
            else:self.work(lambda p=p:self.cached_thumbnail(Path(p),256),finished,lambda e,callback=finished:callback(None),self.media_pool)
            if count>=4:break
    def cached_thumbnail(self,p,size):
        try:
            image=QImage.fromData(self.thumb_cache.get(p,size))
            if not image.isNull():return image
        except Exception:pass
        return image_preview(p,size)
    def selected(self):
        if self.details_active() and not self.detail_sync:
            return [Path(i.data(Qt.ItemDataRole.UserRole)) for i in sorted(self.detail_table.selectionModel().selectedRows(0),key=lambda i:i.row())]
        return [Path(i.data(Qt.ItemDataRole.UserRole)) for i in self.gallery.selectedItems()]
    def schedule_selection(self):
        self.sync_detail_selection()
        self.selection_epoch+=1;self.selection_timer.start()
    def selection_changed(self):
        self.selection_epoch+=1;epoch=self.selection_epoch;paths=self.selected()
        self._result_count(len(paths))
        self.preview_label.clear()
        for t in self.info_pages:t.clear()
        if not paths or self.busy or getattr(self,'renaming',False):return
        p=paths[0];rec=self.db.get_photo(p) or {};self.info.setPlainText(f'{p.name}\n讀取資訊中…')
        def done(v):
            if epoch!=self.selection_epoch:return
            meta,img=v
            if self.details_active():self.detail_model.put_metadata({str(p):meta})
            for t,content in zip(self.info_pages,pages(meta,rec,len(paths))):t.setPlainText(content)
            if img is not None:self.preview_label.setPixmap(QPixmap.fromImage(img))
            elif p.suffix.lower() in VIDEO:self.preview_label.setText('影片｜雙擊開啟播放')
            else:self.preview_label.setText('無影像預覽')
        def task():
            try:img=image_preview(p,260) if p.suffix.lower() not in VIDEO else None
            except Exception:img=None
            return read_metadata(p).to_dict(),img
        self.work(task,done,lambda e: self.info.setPlainText(f'{p.name}\n無法讀取資訊：{e}') if epoch==self.selection_epoch else None,self.media_pool)
    def close_viewer(self):
        if self.viewer is not None:self.viewer.reject()
    def view(self):
        if self.busy:return
        chosen=self.selected()
        if not chosen:return
        p=chosen[0]
        paths=([Path(self.detail_proxy.index(i,0).data(Qt.ItemDataRole.UserRole)) for i in range(self.detail_proxy.rowCount())] if self.details_active() else [Path(self.gallery.item(i).data(Qt.ItemDataRole.UserRole)) for i in range(self.gallery.count())])
        self.close_viewer()
        viewer=Viewer(paths,paths.index(p),self)
        viewer.setWindowModality(Qt.WindowModality.NonModal)
        viewer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.viewer=viewer
        def release(_):
            if self.viewer is viewer:self.viewer=None
        viewer.finished.connect(release);viewer.show()
    def external(self):
        if self.selected():QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.selected()[0])))
    def editor_registry(self):return EditorRegistry(STATE/'external_editors.json')
    def add_external_editor(self):
        if self.busy:return
        path,_=QFileDialog.getOpenFileName(self,'選擇已安裝的外部編輯器','','Windows 程式 (*.exe)')
        if not path:return
        name,ok=QInputDialog.getText(self,'新增外部程式','顯示名稱',text=Path(path).stem)
        if not ok:return
        try:self.editor_registry().add(name,path)
        except Exception as exc:return self.error(exc)
        self.statusBar().showMessage('外部程式已新增',3000)
    def remove_external_editor(self):
        if self.busy:return
        try:data=self.editor_registry().read()
        except Exception as exc:return self.error(exc)
        if not data:return self.error('尚未設定外部程式')
        name,ok=QInputDialog.getItem(self,'移除外部程式','僅移除 PRISMORA 內的設定，不解除安裝',list(data),0,False)
        if not ok:return
        try:self.editor_registry().remove(name)
        except Exception as exc:self.error(exc)
    def open_external_editor(self):
        if self.busy:return
        selected=self.selected()
        if len(selected)!=1 or selected[0].suffix.lower() not in EDITOR_FORMATS:return self.error('請選取一張影像')
        source=selected[0]
        try:data=self.editor_registry().read()
        except Exception as exc:return self.error(exc)
        if not data:return self.error('請先到工具 → 外部編輯器 → 新增外部程式')
        name,ok=QInputDialog.getItem(self,'外部編輯器','選擇已設定的程式',list(data),0,False)
        if not ok:return
        try:program=executable(data[name])
        except Exception as exc:return self.error(exc)
        if QMessageBox.question(self,'使用外部編輯器','將建立獨立副本後交給外部程式，不直接修改原檔。外部程式不受 PRISMORA 密碼鎖保護，請確認你信任該程式。')!=QMessageBox.StandardButton.Yes:return
        default=source.with_name(source.stem+'_編輯'+source.suffix)
        dest,_=QFileDialog.getSaveFileName(self,'儲存編輯副本（不得覆寫）',str(default),f'原始格式 (*{source.suffix})')
        if not dest:return
        def complete(path):
            try:launch_copy(program,path)
            except Exception as exc:return self.error(f'副本已保留：{path}\n外部程式啟動失敗：{exc}')
            self.statusBar().showMessage(f'已開啟編輯副本：{path.name}',5000)
        self.begin(lambda:copy_for_editor(self.engine,program,source,Path(dest)),complete)
    def favorite(self,on):
        if self.selected():
            self.db.batch_update(self.selected(),favorite=on)
            if self.collection and not self.catalog_search:self.open_favorites()
            elif self.filter_mode=='favorite':self.populate()
            else:self.selection_changed()
    def tag(self):
        paths=self.selected()
        if not paths:return self.error('請先選取照片')
        try:
            current=self.db.get_tags_for_paths(paths)
            dialog=TagEditorDialog(self,paths,current)
            if dialog.exec()!=QDialog.DialogCode.Accepted:return
            values=dialog.tags();mode=dialog.mode()
            if mode==TagEditorDialog.APPEND:
                if not values:return
                count=self.db.batch_update(paths,add_tags=values)
                action='已追加'
            else:
                has_existing=any(current.get(str(p.resolve()),[]) for p in paths)
                if not values and has_existing:
                    answer=QMessageBox.question(
                        self,'清除 TAG','輸入內容是空白。確定要清除所有選取照片的 TAG？',
                        QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No,
                    )
                    if answer!=QMessageBox.StandardButton.Yes:return
                count=self.db.batch_set_tags(paths,values)
                action='已更新' if values else '已清除'
        except Exception as e:
            logging.exception('TAG edit failed')
            return self.error(e)
        if self.catalog_search:self._search_changed()
        elif search_text(self.search.text()):self.populate()
        else:self.selection_changed()
        suffix='、'.join(values) if values else '全部 TAG'
        self.statusBar().showMessage(f'{action} {count:,} 張照片的 TAG：{suffix}',6000)
    def rating(self):
        n,ok=QInputDialog.getInt(self,'評等','星數（0–5）',0,0,5)
        if ok and self.selected():self.db.batch_update(self.selected(),rating=n);self.selection_changed()
    def context(self,pos):
        item=self.gallery.itemAt(pos)
        if item is not None and not item.isSelected():self.gallery.clearSelection();item.setSelected(True)
        m=self.make_context_menu()
        try:m.exec(self.gallery.mapToGlobal(pos))
        finally:m.deleteLater()
    def make_context_menu(self):
        m=QMenu(self)
        groups=[('大圖','外部開啟'),('剪下','複製','貼上','移動到資料夾'),('全選','取消選取','反向選取'),('重新命名','批次重新命名','刪除'),('複製影像','複製路徑','在檔案總管開啟'),('加入愛心','取消愛心','編輯 TAG…','評等'),('批次改名與歸檔…','修改 JPEG 拍攝日期…','重複照片檢查','複製詳細資訊','選取匯出')]
        for group in groups:
            if m.actions():m.addSeparator()
            for label in group:m.addAction(self.commands[label])
        m.addSeparator(); view=m.addMenu('檢視')
        for action in self.menuBar().actions():
            if action.text()=='檢視' and action.menu():
                for child in action.menu().actions():view.addAction(child)
                break
        return m
    def rename_selected(self):
        if self.tree.hasFocus():
            idx=self.tree.currentIndex()
            if idx.isValid():self.rename_tree_folder(Path(self.fs.filePath(idx)))
            return
        paths=self.selected()
        if len(paths)!=1:return self.error('F2 請選取一個檔案；多檔請使用工具 → 批次重新命名')
        stem,ok=QInputDialog.getText(self,'重新命名','新檔名（保留副檔名）',text=paths[0].stem)
        if ok:self.apply_rename(paths,[stem])
    def rename_batch(self):
        if self.busy:return self.error('請等待目前作業完成')
        paths=sorted(self.selected(),key=lambda p:str(p).casefold())
        if not paths:return self.error('請先選取檔案')
        # Close the modeless viewer before opening the modal rename dialog.
        # Capture selection first; closing a viewer must not change the rename plan.
        self.close_viewer()
        from batch_rename_dialog import BatchRenameDialog
        from batch_rename_rules import stems_for
        dialog=BatchRenameDialog(self,paths)
        if dialog.exec()!=QDialog.DialogCode.Accepted:return
        template,start,digits,date,capture=dialog.options()
        def names():
            def capture_date(p):
                return read_metadata(p).capture_date
            return stems_for(paths,template,start,digits,date,date_reader=capture_date if capture else None)
        self._rename_work(names,lambda stems:self.apply_rename(paths,stems),'準備命名規則…')
    def _rename_work(self, fn, after, message, control=None, failed=None):
        if self.busy:return self.error('請等待目前作業完成')
        self.close_viewer()
        self.renaming=self.busy=True
        self.selection_timer.stop();self.selection_epoch+=1
        if control is None:
            self.setEnabled(False)
        else:
            cancel,progress=control
            # Keep status-bar cancellation and repaint available; prevent competing mutations.
            controls=[self.centralWidget(),*self.findChildren(QToolBar),*self.commands.values()]
            states=[(item,item.isEnabled()) for item in controls]
            for item,_ in states:item.setEnabled(False)
            bar=QProgressBar(self);bar.setRange(0,0);bar.setMaximumWidth(200)
            button=QPushButton('取消工作',self)
            def cancel_work():cancel.set();button.setEnabled(False);button.setText('停止中…')
            button.clicked.connect(cancel_work)
            self.statusBar().addPermanentWidget(bar);self.statusBar().addPermanentWidget(button)
        self.statusBar().showMessage(message)
        def end():
            if control is None:self.setEnabled(True)
            else:
                for item,enabled in states:item.setEnabled(enabled)
                for item in (bar,button):self.statusBar().removeWidget(item);item.deleteLater()
            self.busy=self.renaming=False
            self.statusBar().clearMessage()
        # This timer is owned by this QWidget. Workers never touch Qt widgets
        # or depend on affinity inferred from a Python closure connected as a slot.
        from queue import SimpleQueue, Empty
        results=SimpleQueue()
        polling=QTimer(self)
        def target():
            try:results.put((True,fn()))
            except Exception as exc:results.put((False,str(exc)))
        def poll():
            # Like drain_results, defer UI completion until authenticated.
            if self.lock_manager.state.locked:return
            if control is not None:
                update=progress[0]
                if len(update)==4:
                    phase,n,total,name=update;path=Path(name) if name else None
                else:phase=message;n,total,path=update
                bar.setRange(0,total);bar.setValue(n)
                self.statusBar().showMessage(f'{phase} {n:,}' + (f'/{total:,}' if total else '') + (f'｜{path.name}' if path else ''))
            try:success,value=results.get_nowait()
            except Empty:return
            polling.stop()
            polling.deleteLater()
            end()
            if success:
                try:after(value)
                except Exception as exc:logging.exception('Operation completion failed');self.error(exc)
            else:
                if failed:failed()
                logging.error('Operation failed: %s',value);self.error(value)
        polling.timeout.connect(poll)
        threading.Thread(target=target,name='photo-file-operation').start()
        polling.start(15)
    def apply_rename(self,paths,stems,undo=False):
        paths,stems=tuple(paths),tuple(stems)
        def prepared(pairs):
            if not pairs:return
            title='復原重新命名' if undo else '批次重新命名'
            # Do not mutate on Cancel; the worker only receives approved pairs.
            self.renaming=True
            try:
                approved=self.preview(['原檔名','新檔名'],[(a.name,b.name) for a,b in pairs],title,'只變更原位置檔名，不複製、移動或覆寫檔案。')
            finally:
                self.renaming=False
            if not approved:return
            db_path=self.db.db_path
            def commit():
                with CatalogDatabase(db_path) as db:
                    return execute_rename(pairs,db)
            def reconcile_after():
                report=reconcile_organize_metadata(self.db,STATE/'catalog_path_history')
                if report['warnings']:logging.error('In-place rename catalog reconciliation warnings: %s',report['warnings'])
                return report
            def finished(done):
                report=reconcile_after()
                self.last_rename=[] if undo else done
                self._refresh_renamed_paths(done)
                self.statusBar().showMessage(f'已原地改名 {len(done):,} 個檔案；Metadata 遷移 {report["migrated"]:,} 筆',5000)
            def failed():
                reconcile_after()
                self.open_folder(self.folder,False)
            self._rename_work(commit,finished,'正在原地改名，請勿拔除磁碟…',failed=failed)
        self._rename_work(lambda:plan_names(paths,stems),prepared,'正在檢查檔名…')
    def _refresh_renamed_paths(self,pairs):
        remap={str(a):str(b) for a,b in pairs}
        chosen={remap.get(str(p),str(p)) for p in self.selected()}
        self.paths=[Path(remap.get(str(p),str(p))) for p in self.paths]
        self.file_stats={remap.get(k,k):v for k,v in self.file_stats.items()}
        self.thumbs={remap.get(p,p):icon for p,icon in self.thumbs.items()}
        self.generation+=1
        self.selection_epoch+=1
        self.pending.clear()
        saved_scroll=self.gallery.verticalScrollBar().value()
        old_block=self.gallery.blockSignals(True)
        try:
            # Simple unfiltered icon/list view: when the sort order is unchanged,
            # update names in place and retain selection, icons and model indexes.
            # Other cases deliberately use the proven full refresh path.
            from batch_rename_rules import unchanged_gallery_order
            fast=(not self.details_active() and self.filter_mode=='all' and not self.search.text() and
                  unchanged_gallery_order(self.paths,self.file_stats,self.ext_filter,getattr(self,'sort_mode','name'),
                    (self.gallery.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.gallery.count())),remap))
            if fast:
                self.gallery.setUpdatesEnabled(False)
                try:
                    for i in range(self.gallery.count()):
                        item=self.gallery.item(i);key=item.data(Qt.ItemDataRole.UserRole)
                        if key in remap:
                            path=remap[key];item.setText(Path(path).name);item.setData(Qt.ItemDataRole.UserRole,path);item.setToolTip(path)
                    self.gallery.thumbnail_refs={remap.get(k,k):v for k,v in self.gallery.thumbnail_refs.items()}
                finally:self.gallery.setUpdatesEnabled(True)
            else:
                self.populate()
                for i in range(self.gallery.count()):
                    item=self.gallery.item(i)
                    if item.data(Qt.ItemDataRole.UserRole) in chosen:item.setSelected(True)
            self.gallery.verticalScrollBar().setValue(saved_scroll)
        finally:
            self.gallery.blockSignals(old_block)
        self.sync_detail_selection()
        # No EXIF or image reload is triggered by renaming.
        visible=self.selected()
        self.count.setText(f'{self.gallery.count():,} 個媒體檔案｜已選取 {len(visible):,} 個｜Ctrl + 滾輪縮放')
        if visible:
            self.info.setPlainText(f'{visible[0].name}\n改名完成；重新選取可查看詳細資訊。')
    def undo_rename(self):
        pairs=getattr(self,'last_rename',[])
        if not pairs:return self.error('本次工作階段沒有可復原的改名')
        self.apply_rename([b for a,b in pairs],[a.stem for a,b in pairs],undo=True)
    def destination(self):
        v=QFileDialog.getExistingDirectory(self,'選擇目的資料夾',str(self.folder))
        if v and in_recovery(Path(v)):self.error('禁止選擇復原區');return None
        return Path(v) if v else None
    def naming_dialog(self,dated=True, allow_move=False, *, smoke=False, archive_paths=None):
        archive=archive_paths is not None
        d=QDialog(self);d.setWindowTitle('批次改名與歸檔 - PRISMORA' if archive else '檔名與資料夾整理設定');d.resize(1120 if archive else 720,700)
        if archive:d.setObjectName('archiveNamingDialog')
        outer=QVBoxLayout(d);row=QHBoxLayout();outer.addLayout(row,1)
        scroll=QScrollArea();scroll.setWidgetResizable(True);form=QWidget();f=QFormLayout(form);scroll.setWidget(form);row.addWidget(scroll,3)
        fields=[QLineEdit() for _ in range(4)]
        destination=QLineEdit();destination.setReadOnly(True);destination.setObjectName('archiveDestination')
        operation=QComboBox();operation.setObjectName('archiveOperation');operation.addItems(['複製到照片庫（保留來源）','移動到照片庫（原位置移走，可復原）'])
        if archive:
            f.addRow(QLabel(f'本次處理 {len(archive_paths):,} 個檔案'))
            f.addRow('操作方式',operation)
            choose_dest=QPushButton('選擇照片庫…');dest_row=QHBoxLayout();dest_row.addWidget(destination,1);dest_row.addWidget(choose_dest);f.addRow('目的資料夾',dest_row)
            def pick_destination():
                chosen=self.destination()
                if chosen is not None:destination.setText(str(chosen))
            choose_dest.clicked.connect(pick_destination)
        screenshot_route=QCheckBox('將辨識的截圖放到獨立資料夾');screenshot_route.setObjectName('archiveScreenshotRoute')
        screenshot_folder=QLineEdit('SCREENSHOTS');screenshot_folder.setObjectName('archiveScreenshotFolder')
        screenshot_name=QComboBox();screenshot_name.setObjectName('archiveScreenshotName')
        screenshot_name.addItems(['沿用一般照片命名','截圖_2026-12-18_001.PNG（完整日期）','截圖_2026_001.PNG（僅年份）','保留原檔名'])
        screenshot_overrides={}
        if archive:
            f.addRow(QLabel('截圖處理'))
            f.addRow(screenshot_route);f.addRow('截圖資料夾',screenshot_folder);f.addRow('截圖命名',screenshot_name)
            screenshot_hint=QLabel('只依明確截圖檔名或來源資料夾判斷；未辨識者照原規則。獨立流水號沿用起始值與位數；無日期使用 Unknown_Date。可雙擊右側分類修正前 50 組。');screenshot_hint.setWordWrap(True);f.addRow(screenshot_hint)
        template=QLineEdit();template.setObjectName('archiveTemplate');template.setPlaceholderText('空白使用原有命名規則；例如 %D_旅行_%N');f.addRow('檔名模板',template)
        hint=QLabel('* 原檔名｜%D 日期｜%N 流水號；模板先套用，再套用下方尋找取代、前後綴及進階規則。');hint.setWordWrap(True);f.addRow(hint)
        start=QSpinBox();start.setObjectName('archiveStart');start.setRange(0,999999999);start.setValue(1);f.addRow('起始流水號',start)
        digits=QSpinBox();digits.setObjectName('archiveDigits');digits.setRange(1,9);digits.setValue(3);f.addRow('流水號位數',digits)
        for label,w in zip(['前綴','後綴','尋找字串','取代為'],fields):f.addRow(label,w)
        date=QCheckBox('預設日期命名及分類（模板非空時檔名以模板為準）');date.setChecked(dated);f.addRow(date);regex=QCheckBox('正規表示式');f.addRow(regex);seq=QCheckBox('追加流水號');f.addRow(seq)
        layout=QComboBox();layout.setObjectName('archiveLayout');layout.addItems(['依日期命名選項','不建立子資料夾','年／完整日期','年／月','自訂','僅年份','僅完整日期','媒體類型／年／完整日期']);f.addRow('資料夾層級',layout)
        custom=QLineEdit('{YYYY}/{DATE}');f.addRow('自訂層級',custom);f.addRow(QLabel('欄位：{YYYY} {MM} {DD} {DATE} {YM} {TYPE} {EXT} {LOCATION} {CATEGORY}'))
        location=QLineEdit();location.setPlaceholderText('選填，例如：竹北；不自動定位');f.addRow('地點',location)
        category=QLineEdit();category.setPlaceholderText('選填，例如：旅行');f.addRow('分類',category)
        override=QLineEdit();override.setObjectName('archiveDate');override.setPlaceholderText('YYYY-MM-DD（選填，僅影響名稱）');f.addRow('指定日期',override)
        move=QCheckBox('移動原檔（不保留原位置，可復原）');move.setVisible(allow_move);f.addRow(move)
        advanced=[];rule_btn=QPushButton('進階規則鏈（0）');f.addRow(rule_btn)
        sample=(list(archive_paths[:1]) if archive else self.selected()) or [Path('IMG_001.JPG')];sample=sample[0];preview=QLabel();preview.setWordWrap(True);f.addRow('命名範例',preview)
        live=None
        if archive:
            pane=QVBoxLayout();row.addLayout(pane,4);heading=QLabel('即時預覽（前 50 個媒體群組；日期為示例，下一步讀取實際日期及檢查全部衝突）');heading.setWordWrap(True);pane.addWidget(heading)
            live=QTableWidget(0,3);live.setObjectName('archiveLivePreview');live.setHorizontalHeaderLabels(['原始檔名','目的相對路徑','截圖分類']);live.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers);live.horizontalHeader().setStretchLastSection(True);pane.addWidget(live,1)
            from takeout import media_groups
            from itertools import islice
            examples=tuple(islice(media_groups(archive_paths),50))
            example_paths=tuple(path for group in examples for path in group)
            live_paths=[]
            def toggle_screenshot(row,_column):
                if _column!=2 or not (screenshot_route.isChecked() or screenshot_name.currentIndex()):return
                if not 0<=row<len(live_paths):return
                path=live_paths[row]
                if path.suffix.casefold() not in IMAGE_EXTS:return
                try:n=archive_namer(current(),example_paths,screenshot_overrides)
                except Exception:return
                screenshot_overrides[path]=not bool(n.classification(path));refresh()
            live.cellDoubleClicked.connect(toggle_screenshot)
        def current():
            return dict(zip(('prefix','suffix','old','replacement'),[w.text() for w in fields]))|{'dated':date.isChecked(),'regex':regex.isChecked(),'sequence':seq.isChecked(),'layout':layout.currentIndex(),'custom':custom.text(),'date_override':override.text().strip(),'location':location.text().strip(),'category':category.text().strip(),'rules':advanced[:],'template':template.text(),'start':start.value(),'digits':digits.value(),'screenshot_folder_enabled':archive and screenshot_route.isChecked(),'screenshot_folder':screenshot_folder.text(),'screenshot_name_mode':screenshot_name.currentIndex() if archive else 0}
        def refresh(*_):
            custom.setEnabled(layout.currentIndex()==4)
            number_enabled='%N' in template.text() or (archive and screenshot_name.currentIndex() in (1,2))
            start.setEnabled(number_enabled);digits.setEnabled(number_enabled)
            screenshot_folder.setEnabled(screenshot_route.isChecked())
            try:
                namer=archive_namer(current(),example_paths,screenshot_overrides) if archive else profile_namer(current());known=namer(sample,0,'2024:02:29 12:00:00')
                try:unknown=namer(sample,0,None)
                except ValueError:unknown='未取得拍攝日期時停止，請指定日期'
                preview.setText('有日期：'+known+'\n未知日期：'+unknown)
                if live is not None:
                    rows=[];live_paths.clear()
                    for i,group in enumerate(examples):
                        rel=Path(namer(group[0],i,'2024:02:29 12:00:00'))
                        for path in group:
                            live_paths.append(path)
                            rows.append((path.name,str(rel if path==group[0] else rel.with_suffix(path.suffix)),namer.classification(path) or '一般媒體'))
                    live.setRowCount(len(rows))
                    for i,values in enumerate(rows):
                        for j,value in enumerate(values):live.setItem(i,j,QTableWidgetItem(value))
            except Exception as e:
                preview.setText('規則錯誤：'+str(e))
                if live is not None:live_paths.clear();live.setRowCount(0)
        def edit_rules():
            dlg=RuleEditor(d,self.presets,advanced,sample)
            if dlg.exec()==QDialog.DialogCode.Accepted:advanced[:]=dlg.rules;rule_btn.setText(f'進階規則鏈（{len(advanced)}）');refresh()
        rule_btn.clicked.connect(edit_rules)
        def apply(p):
            p=validate_profile(p)
            for k,w in zip(('prefix','suffix','old','replacement'),fields):w.setText(p[k])
            template.setText(p['template']);start.setValue(p['start']);digits.setValue(p['digits']);operation.setCurrentIndex(0)
            if archive:
                screenshot_overrides.clear();screenshot_route.setChecked(p['screenshot_folder_enabled']);screenshot_folder.setText(p['screenshot_folder']);screenshot_name.setCurrentIndex(p['screenshot_name_mode'])
            date.setChecked(p['dated']);regex.setChecked(p['regex']);seq.setChecked(p['sequence']);layout.setCurrentIndex(p['layout']);custom.setText(p['custom']);override.setText(p['date_override']);location.setText(p['location']);category.setText(p['category']);advanced[:]=p['rules'];rule_btn.setText(f'進階規則鏈（{len(advanced)}）');move.setChecked(False);refresh()
        def choose(title):
            data=self.profiles.load()
            if not data:QMessageBox.information(d,'完整範本','尚無完整範本');return None,data
            name,ok=QInputDialog.getItem(d,title,'選擇完整範本',sorted(data),0,False);return (name if ok else None),data
        def save_profile():
            try:
                p=validate_profile(current());name,ok=QInputDialog.getText(d,'儲存完整範本','名稱')
                if not ok:return
                name=name.strip();exists=name in self.profiles.load()
                if exists and QMessageBox.question(d,'更新範本','確定更新同名範本？')!=QMessageBox.StandardButton.Yes:return
                self.profiles.save(name,p,replace=exists)
            except Exception as e:QMessageBox.warning(d,'範本無法儲存',str(e))
        def load_profile():
            try:
                name,data=choose('載入完整範本')
                if name is not None:apply(data[name])
            except Exception as e:QMessageBox.warning(d,'載入失敗',str(e))
        def delete_profile():
            try:
                name,_=choose('刪除完整範本')
                if name is not None and QMessageBox.question(d,'刪除範本','確定刪除所選範本？不會刪除照片。')==QMessageBox.StandardButton.Yes:self.profiles.delete(name)
            except Exception as e:QMessageBox.warning(d,'刪除範本失敗',str(e))
        bar=QHBoxLayout()
        for label,fn in [('儲存完整範本',save_profile),('載入完整範本',load_profile),('刪除範本',delete_profile)]:
            btn=QPushButton(label);btn.clicked.connect(fn);bar.addWidget(btn)
        f.addRow(bar);f.addRow(QLabel('範本保存命名、資料夾、地點、分類、指定日期及截圖設定；移除來源選項不保存，載入時一律取消。'))
        for w in fields+[custom,override,location,category,template]:w.textChanged.connect(refresh)
        start.valueChanged.connect(refresh);digits.valueChanged.connect(refresh)
        for w in [date,regex,seq]:w.toggled.connect(refresh)
        layout.currentIndexChanged.connect(refresh)
        screenshot_route.toggled.connect(refresh);screenshot_folder.textChanged.connect(refresh);screenshot_name.currentIndexChanged.connect(refresh);refresh()
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel)
        def accept_checked():
            try:
                validate_profile(current())
                if archive:
                    if not destination.text():raise ValueError('請選擇目的照片庫')
                    target=reject_links(Path(destination.text()))
                    if not target.is_dir() or in_recovery(target):raise ValueError('目的照片庫無效')
                    if target==STATE.resolve() or STATE.resolve() in target.parents or target in STATE.resolve().parents:raise ValueError('禁止使用包含程式內部資料的目的地')
                    # This is a UI-only lexical overlap check. The background planners recheck every path/link.
                    inside=[p.is_relative_to(target) for p in archive_paths]
                    if any(inside) and (operation.currentIndex()==0 or not all(inside)):raise ValueError('來源與目的地重疊；只有全部來源位於目的地內的原地移動可執行')
            except Exception as e:return QMessageBox.warning(d,'命名或目的地設定無效',str(e))
            d.accept()
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText('檢查並預覽' if archive else '確定');buttons.accepted.connect(accept_checked);buttons.rejected.connect(d.reject);outer.addWidget(buttons)
        if smoke:
            apply({'prefix':'Smoke_','suffix':'','old':'','replacement':'','dated':True,'regex':False,'sequence':False,'layout':4,'custom':'{LOCATION}/{CATEGORY}/{YYYY}','location':'Family','category':'Trip','date_override':'2024-02-29','rules':[]});assert 'Family' in preview.text() and 'Smoke_' in preview.text();assert not move.isChecked();return profile_namer(current())
        if d.exec()!=QDialog.DialogCode.Accepted:return None
        if archive:return Path(destination.text()),operation.currentIndex()==1,archive_namer(current(),archive_paths,screenshot_overrides)
        self.remove_source=allow_move and move.isChecked();return profile_namer(current())
    def preview(self,headers,rows,title,notice=None,*,media_paths=None,paged=False):
        if media_paths is not None and len(media_paths)!=len(rows):raise ValueError("預覽媒體與資料列不符")
        d=QDialog(self);d.setWindowTitle(title);d.resize(1050,600);l=QVBoxLayout(d)
        label=QLabel();label.setWordWrap(True);l.addWidget(label)
        table=QTableWidget(0,len(headers));table.setHorizontalHeaderLabels(headers);table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        page=QSpinBox(d);page.setRange(1,max(1,(len(rows)+999)//1000) if paged else 1)
        def show_page():
            start=(page.value()-1)*1000
            subset=rows[start:start+1000]
            table.clearContents();table.setRowCount(len(subset))
            for i,row in enumerate(subset):
                for j,v in enumerate(row):table.setItem(i,j,QTableWidgetItem(str(v)))
            label.setText(f'共 {len(rows):,} 筆，顯示 {start+1 if subset else 0:,}–{start+len(subset):,} 筆。'+(notice or '只複製缺漏或新命名檔案；不覆寫、不刪除。'))
            table.resizeColumnsToContents()
        table.horizontalHeader().setStretchLastSection(True);l.addWidget(table)
        if paged:
            nav=QHBoxLayout();nav.addWidget(QLabel('頁碼'));nav.addWidget(page);nav.addWidget(QLabel(f'/ {page.maximum():,}'));nav.addStretch();l.addLayout(nav)
            page.valueChanged.connect(lambda _:show_page())
        show_page()
        if media_paths is not None and table.rowCount():
            # Reuse the viewer for one selected, verified staged file at a time.
            d.setObjectName('stagedMediaPreview');table.setObjectName('stagedMediaTable')
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows);table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            def view_media():
                i=table.currentRow()
                if 0<=i<table.rowCount():Viewer([Path(media_paths[(page.value()-1)*1000+i])],0,d).exec()
            button=QPushButton('預覽選取照片／影片');button.setObjectName('stagedMediaView');button.clicked.connect(view_media);l.addWidget(button)
            table.cellDoubleClicked.connect(lambda *_:view_media());table.selectRow(0)
        b=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel);b.button(QDialogButtonBox.StandardButton.Ok).setText('確認執行');b.accepted.connect(d.accept);b.rejected.connect(d.reject);l.addWidget(b);return d.exec()==QDialog.DialogCode.Accepted
    def cancel_usb(self):
        if self.usb_cancel is not None:
            self.usb_cancel.set(); self.cancel_usb_button.setEnabled(False); self.statusBar().showMessage('正在取消 USB 讀取…')
    def begin_usb(self,fn,done,cancel,failed=None,progress=None):
        if self.busy:return self.error('已有操作正在執行')
        self.close_viewer()
        self.usb_cancel=cancel;self.cancel_usb_button.setEnabled(True);self.cancel_usb_button.show();self.busy=True;self.menuBar().setEnabled(False);self.statusBar().showMessage('USB 讀取中，可按取消；請勿拔線')
        bar=timer=None
        if progress is not None:
            bar=QProgressBar(self);bar.setRange(0,0);bar.setMaximumWidth(200);self.statusBar().addPermanentWidget(bar)
            timer=QTimer(self)
            def refresh_usb_progress():
                phase,n,total,name=progress[0]
                bar.setRange(0,max(1,total));bar.setValue(n)
                if not cancel.is_set():self.statusBar().showMessage(f'{phase} {n:,}/{total:,}'+(f'｜{name}' if name else ''))
            timer.timeout.connect(refresh_usb_progress);timer.start(200);refresh_usb_progress()
        def end():
            if timer is not None:timer.stop();timer.deleteLater()
            if bar is not None:self.statusBar().removeWidget(bar);bar.deleteLater()
            self.usb_cancel=None;self.cancel_usb_button.hide();self.busy=False;self.menuBar().setEnabled(True);self.statusBar().clearMessage()
        def bad(e):
            end()
            if failed:failed()
            self.error(str(e)+'\n請重新連接、解鎖並信任 iPhone，再由匯入選單重新掃描。')
        def ok(v):
            if cancel.is_set():return bad('USB 操作已取消')
            end();done(v)
        self.work(fn,ok,bad,self.usb_pool)
    def begin(self,fn,done,cleanup=None):
        if self.busy:return self.error('已有操作正在執行')
        self.close_viewer()
        self.busy=True;self.statusBar().showMessage('處理中，請勿拔除磁碟…');self.menuBar().setEnabled(False)
        def end():self.busy=False;self.menuBar().setEnabled(True);self.statusBar().clearMessage()
        def ok(v):end();done(v)
        def bad(e):
            end()
            if cleanup:cleanup()
            self.error(e+'\n如操作部分完成，請檢查目的及復原區，並從復原整理查看紀錄。')
        self.work(fn,ok,bad)
    def copy_plan(self,sources,dest,namer,meta=None,groups=None,cleanup=None,restore_metadata=False,expected_hashes=None,preserve=None,*,confirm_preview=True,read_dates=True,archive=False):
        if self.busy:
            if cleanup:cleanup()
            return self.error('已有操作正在執行')
        manager=ImportExportManager(dest,self.engine,namer)
        usb=expected_hashes is not None
        dedup=usb
        if archive:
            dedup=QMessageBox.question(self,'目的照片庫去重','是否比對目的照片庫，略過內容完全相同的照片及影片？來源保留，同名不同內容不覆蓋。',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.Yes)==QMessageBox.StandardButton.Yes
        cancel=threading.Event();progress=[('匯入規劃',0,len(sources),'')]
        def report(*args):progress[0]=args
        def run(fn,done):
            if usb:self.begin_usb(fn,done,cancel,preserve or cleanup,progress)
            else:
                # Reuse the existing status-bar worker, with dynamic phase labels.
                self._rename_work(fn,done,'匯入／整理中…',control=(cancel,progress),failed=cleanup)
        def planned(value):
            if cancel.is_set():
                if cleanup:cleanup()
                return
            plan,matched=value
            if confirm_preview and not self.preview(['來源','目的','警告／分類' if archive else '警告'],[(a.source,matched.get(a.source,a.dest),'相同內容，略過' if a.source in matched else ('；'.join(filter(None,(a.warning,namer.classification(a.source) or '一般媒體'))) if archive and hasattr(namer,'classification') else a.warning)) for a in plan],('複製並歸檔預覽' if archive else '匯入／整理預覽'), 'JPEG 副本補寫缺失日期及 GPS；保留既有 EXIF，非 JPEG 原樣複製。來源不變。' if restore_metadata else ('可選取前 1,000 筆暫存媒體預覽；同名不同內容續號保留，不修改手機。' if usb else ('依預覽新檔名複製至照片庫，原始檔名與路徑保留；同名異內容另編號，不覆寫。' if archive else None)),**({'media_paths':[a.source for a in plan]} if usb else {})):
                if cleanup:cleanup()
                return
            def done(results):
                if cleanup:cleanup()
                QMessageBox.information(self,'完成',f'已驗證複製 {len(results)} 個檔案，略過相同內容 {len(matched)} 個。來源保留。\nMetadata 已補寫：{sum(bool(r.get("metadata_changed")) for r in results)}；警告：{sum(bool(r.get("warning")) for r in results)}');self.open_folder(dest)
            def publish():
                if dedup:verify_existing_imports(plan,matched,dest,cancel)
                pending=tuple(a for a in plan if a.source not in matched)
                return manager.execute_import(pending,restore_metadata=restore_metadata,cancel=cancel,progress=report)
            progress[0]=('安全匯入',0,len(plan)-len(matched),'')
            run(publish,done)
        def build_plan():
            plan=manager.preview_import(sources,metadata=meta,source_groups=groups,cancel=cancel,progress=report,read_dates=read_dates)
            if usb and (len(plan)!=len(expected_hashes) or any(expected_hashes.get(a.source)!=a.sha256 for a in plan)):
                raise ValueError('USB 暫存檔在預覽前發生變更，停止匯入。')
            return plan,find_existing_imports(plan,dest,cancel=cancel,progress=report) if dedup else {}
        run(build_plan,planned)
    def archive_selected(self):
        if self.busy:return self.error('已有操作正在執行')
        paths=self.selected()
        if not paths:
            if not self.gallery.count():return self.error('沒有可歸檔的檔案')
            if QMessageBox.question(self,'批次改名與歸檔','未選取檔案，是否處理目前篩選結果的全部檔案？',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
            paths=[Path(self.gallery.item(i).data(Qt.ItemDataRole.UserRole)) for i in range(self.gallery.count())]
        paths=self.choose_organize_paths(paths)
        if not paths:return
        # Freeze deterministic ordering and keep one continuous approved plan.
        paths=tuple(sorted(paths,key=lambda p:(str(p).casefold(),str(p))))
        settings=self.naming_dialog(True,archive_paths=paths)
        if settings is None:return
        dst,move,namer=settings
        if move:
            in_place=all(p.is_relative_to(dst) for p in paths)
            self.organize_plan(paths,dst,namer,in_place)
        else:self.copy_plan(paths,dst,namer,archive=True)
    def export_selected(self):
        paths=self.selected()
        if not paths:
            if not self.gallery.count():return self.error('沒有可匯出的檔案')
            if QMessageBox.question(self,'匯出全部顯示檔案','未選取檔案，是否匯出目前篩選結果的全部檔案？',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
            paths=[Path(self.gallery.item(i).data(Qt.ItemDataRole.UserRole)) for i in range(self.gallery.count())]
        dst=self.destination()
        if dst is None:return
        namer=self.naming_dialog(False)
        if namer:self.copy_plan(paths,dst,namer)
    def organize_plan(self,paths,dst,namer,in_place):
        cancel=threading.Event();progress=[('整理規劃',0,len(paths),'')]
        def report_plan(n,total,path):progress[0]=('整理規劃',n,total,path)
        def planned(plan):
            if cancel.is_set():return
            if not plan:return self.error('沒有需要改名或整理的檔案')
            if not self.preview(['來源','目的','截圖分類'],[(a.source,a.dest,(namer.classification(a.source) or '一般媒體') if hasattr(namer,'classification') else '') for a in plan],'移動並歸檔預覽（可復原）','同磁碟直接移動並記錄原路徑；跨磁碟先驗證複製再保留復原原檔。不覆寫。',paged=True):return
            if QMessageBox.question(self,'再次確認移動','確定依預覽改名並移走原位置檔案？同磁碟直接移動；跨磁碟保留復原原檔。請先使用照片副本測試。',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
            progress[0]=('整理驗證',0,len(plan),'')
            def report(n,total,path):progress[0]=('照片重整',n,total,path)
            def preflight(n,total,path):progress[0]=('整理驗證',n,total,path)
            def reconcile_after():
                report=reconcile_organize_metadata(self.db,self.organizer.logs)
                if report['warnings']:
                    logging.error('Organizer metadata reconciliation warnings: %s',report['warnings'])
                return report
            def finished(result):
                log,rows=result
                report=reconcile_after()
                status='已停止' if cancel.is_set() else ('完成' if len(rows)==len(plan) else '部分完成')
                message=f'已整理 {len(rows)}/{len(plan)} 筆。Metadata 遷移 {report["migrated"]} 筆；封存衝突 {report["archived_conflicts"]} 筆；可從復原整理還原原路徑。'
                native_count=sum(row.get('mode')=='native' for row in rows)
                recovery_count=sum(bool(row.get('recovery')) for row in rows)
                message+=chr(10)+f'同磁碟直接搬移：{native_count:,}；跨磁碟保留復原原檔：{recovery_count:,}；計畫未完成：{len(plan)-len(rows):,}。'
                if recovery_count:message+=chr(10)+'復原原檔位於來源資料夾的復原區，並非搬移失敗；請勿直接刪除。'
                if log:message+=chr(10)+f'完整操作日誌：{log}'
                if report['warnings']:message+=chr(10)+'部分 Metadata 尚待核對，原始紀錄已保留。'
                QMessageBox.information(self,status,message);self.open_folder(dst)
            def failed():
                report=reconcile_after()
                self.open_folder(self.folder,False)
                if report['warnings']:logging.error('Organizer partial operation needs catalog review: %s',report['warnings'])
            self._rename_work(lambda:self.organizer.execute(plan,cancel=cancel,progress=report,preflight_progress=preflight),finished,'照片重整中…',control=(cancel,progress),failed=failed)
        self._rename_work(lambda:preview_organize(paths,dst,namer,in_place=in_place,number_conflicts=True,native=True,cancel=cancel,progress=report_plan),planned,'整理規劃中…',control=(cancel,progress))
    def undo_organize(self):
        logs=self.organizer.recent()
        if not logs:return self.error('沒有整理紀錄')
        choices=[f'{datetime.datetime.fromtimestamp(p.stat().st_mtime):%Y-%m-%d %H:%M:%S}  {p.stem}' for p in logs]
        chosen,ok=QInputDialog.getItem(self,'還原整理前的檔名與位置','選擇操作紀錄',choices,0,False)
        if ok and QMessageBox.question(self,'復原確認','還原原路徑？已變更或有衝突的檔案會保留並停止。')==QMessageBox.StandardButton.Yes:
            def reconcile_after():
                report=reconcile_organize_metadata(self.db,self.organizer.logs)
                if report['warnings']:logging.error('Organizer undo metadata reconciliation warnings: %s',report['warnings'])
            def done(rows):
                reconcile_after()
                QMessageBox.information(self,'復原結果',f'已復原 {len(rows)} 筆，Metadata 已同步核對。')
                self.open_folder(self.folder,False)
            self.begin(lambda:self.organizer.undo(logs[choices.index(chosen)]),done,cleanup=reconcile_after)
    def find_duplicates(self):
        from auto_dedup import media_scope,plan_duplicates
        if self.busy:return
        visible=([Path(self.detail_proxy.index(i,0).data(Qt.ItemDataRole.UserRole)) for i in range(self.detail_proxy.rowCount())] if self.details_active() else [Path(self.gallery.item(i).data(Qt.ItemDataRole.UserRole)) for i in range(self.gallery.count()) if not self.gallery.item(i).isHidden()])
        paths=media_scope(visible,self.selected())
        if not paths:return self.error('目前範圍沒有可比對的照片或影片')
        def ready(plan):
            if not plan:return QMessageBox.information(self,'重複照片','沒有可安全單檔回收的重複媒體；Live Photo 配對檔保留。')
            notice=f'本次將全部 {len(plan):,} 個重複媒體移入 PRISMORA 可復原區；每組保留指定檔案。Live Photo 配對檔不會單獨移除。'
            if len(plan)>1000:notice+=f'每頁顯示 1,000 筆，可切換頁碼，確認將處理全部 {len(plan):,} 筆。'
            if not self.preview(['將移入可復原區的檔案','保留的檔案'],[(p,keep) for p,keep,_ in plan],'重複媒體回收預覽',notice,paged=True):return
            if QMessageBox.question(self,'自動清理重複檔案',f'確定將全部 {len(plan):,} 個重複媒體（包含未顯示的項目）移入 PRISMORA 可復原區？可使用「復原重複照片」還原原路徑。',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
            self._execute_duplicate_plan(plan,None,None)
        cancel=threading.Event();progress=[(0,0,None)]
        def report(n,total,path):progress[0]=(n,total,path)
        self._rename_work(lambda:plan_duplicates(paths,self.folder,cancel=cancel,progress=report),lambda plan:ready(plan) if not cancel.is_set() else None,'正在比對重複檔案…',control=(cancel,progress))
    def _execute_duplicate_plan(self,plan,trash=None,execute=None):
        if self.busy:return self.error('已有操作正在執行')
        from auto_dedup import recycle_with_display_aliases
        plan=tuple(plan);displayed=tuple(self.paths)
        self._quiesce_recycle_readers()
        cancel=threading.Event();progress=[(0,len(plan),None)]
        def report(n,total,path):progress[0]=(n,total,path)
        def execute_recoverable(actions,_trash,wait_for_readers,*,cancel=None,progress=None):
            if not wait_for_readers(15000):
                raise SafetyError('媒體讀取工作未能安全停止，取消重複檔案操作')
            with CatalogDatabase(self.db.db_path) as worker_db:
                _,moved,errors=self.duplicates.execute(actions,db=worker_db,cancel=cancel,progress=progress,return_details=True)
            return moved,errors
        def reconcile_after():
            report=reconcile_duplicate_metadata(self.db,self.duplicates.logs)
            if report['warnings']:logging.error('Duplicate metadata reconciliation warnings: %s',report['warnings'])
            return report
        def done(result):
            moved,errors,removed=result
            report=reconcile_after()
            logging.info('Dedup UI refresh begin: %d moved to recovery, %d retained',len(moved),len(errors))
            self._refresh_deleted_paths(removed)
            if not moved:self.selection_changed()
            details=chr(10).join([f'{p.name}: {e}' for p,e in errors[:20]]+report['warnings'][:8])
            QMessageBox.information(self,'重複檔案清理結果',f'已移入可復原區 {len(moved)} 個，保留未處理 {len(errors)} 個。'+(chr(10)+details if details else ''))
            logging.info('Dedup result dialog closed')
        def failed():
            reconcile_after()
            self.open_folder(self.folder,False)
        self._rename_work(lambda:recycle_with_display_aliases(plan,displayed,execute_recoverable,None,self.media_pool.waitForDone,cancel=cancel,progress=report),done,'正在移入重複檔案可復原區…',control=(cancel,progress),failed=failed)
    def undo_duplicates(self):
        logs=self.duplicates.recent()
        if not logs:return self.error('沒有重複照片清除紀錄')
        choices=[f'{datetime.datetime.fromtimestamp(p.stat().st_mtime):%Y-%m-%d %H:%M:%S}  {p.stem}' for p in logs]
        name,ok=QInputDialog.getItem(self,'復原重複照片','選擇操作紀錄',choices,0,False)
        if ok and QMessageBox.question(self,'復原確認','還原原路徑？同名衝突時停止，不覆寫。')==QMessageBox.StandardButton.Yes:
            def done(n):
                report=reconcile_duplicate_metadata(self.db,self.duplicates.logs)
                message=f'已復原 {n} 筆。'
                if report['warnings']:message+='\\n'+ '\\n'.join(report['warnings'][:8])
                QMessageBox.information(self,'復原結果',message)
                self.open_folder(self.folder,False)
            log=logs[choices.index(name)]
            def execute_undo():
                with CatalogDatabase(self.db.db_path) as worker_db:
                    return self.duplicates.undo(log,db=worker_db)
            self.begin(execute_undo,done)
    def import_iphone(self):
        if os.name!='nt':return self.error('iPhone USB 匯入僅支援 Windows')
        cancel=threading.Event();progress=[('偵測 iPhone',0,0,'')]
        def report(phase,n,total,name):progress[0]=(phase,n,total,name)
        usb=IPhoneUSB(ShellBridge(cancel,report))
        def detected(devices):
            if not devices:return self.error('未偵測到可攜式裝置。請連接 iPhone、解鎖並信任電腦。')
            labels=[f'{i+1}. {d.name}' for i,d in enumerate(devices)]
            label,ok=QInputDialog.getItem(self,'來源裝置','選擇 iPhone',labels,0,False)
            if not ok:return
            device=devices[labels.index(label)]
            def scanned(items):
                if not items:return self.error('沒有讀到手機媒體。請確認 iPhone 已解鎖、信任及原始檔可讀。')
                if any(i.size<=0 for i in items):return self.error('部分媒體未提供可靠大小，無法安全匯入全部。請下載原始檔並重新連接。')
                settings=self.iphone_import_settings(device,items)
                if settings is None:return
                dst,rename,namer=settings
                # Prefer same-volume sibling staging: no second full local copy.
                # Root targets/permission failures retain the existing safe copy path.
                native=False
                try:
                    dst=reject_links(dst)
                    if dst.parent==dst:raise OSError('磁碟根目錄')
                    tmp=Path(tempfile.mkdtemp(prefix='.prismora_usb_',dir=dst.parent))
                    native=tmp.stat().st_dev==dst.stat().st_dev
                except OSError:
                    tmp=Path(tempfile.mkdtemp(prefix='pm_iphone_'))
                self.stage=tmp
                def cleanup():shutil.rmtree(tmp,ignore_errors=True);self.stage=None
                def preserve():
                    self.stage=None
                    self.statusBar().showMessage('USB 未完成；暫存隔離保留：'+str(tmp))
                def staged(result):
                    paths,groups,hashes=result
                    if not native:
                        return self.copy_plan(paths,dst,namer,groups=groups,cleanup=cleanup,expected_hashes=hashes,preserve=preserve,confirm_preview=False,read_dates=rename)
                    manager=ImportExportManager(dst,self.engine,namer)
                    def done(value):
                        published,matched=value;cleanup();QMessageBox.information(self,'匯入完成',f'已匯入 {len(published):,} 筆，略過相同內容 {len(matched):,} 筆。手機原檔保留。');self.open_folder(dst)
                    self.begin_usb(lambda:publish_staged_media(manager,paths,groups,hashes,tmp,rename=rename,cancel=cancel,progress=report),done,cancel,preserve,progress)
                progress[0]=('USB 複製',0,len(items),'')
                self.begin_usb(lambda:usb.stage(device,items,tmp,dst,progress=report,native_publish=native),staged,cancel,preserve,progress=progress)
            self.begin_usb(lambda:usb.scan(device),scanned,cancel)
        self.begin_usb(usb.devices,detected,cancel)
    def iphone_import_settings(self,device,items):
        d=QDialog(self);d.setObjectName('iphoneFullImport');d.setWindowTitle('iPhone 全部匯入');f=QFormLayout(d)
        f.addRow('來源裝置',QLabel(device.name));f.addRow('匯入範圍',QLabel(f'全部可讀照片與影片：{len(items):,} 筆｜{sum(i.size for i in items)/1048576:,.1f} MB'))
        path=QLineEdit(str(self.folder));path.setObjectName('iphoneDestination');pick=QPushButton('瀏覽…');row=QHBoxLayout();row.addWidget(path,1);row.addWidget(pick);f.addRow('目的資料夾',row)
        def browse():
            folder=self.destination()
            if folder is not None:path.setText(str(folder))
        pick.clicked.connect(browse);rename=QCheckBox('重新命名檔案');rename.setObjectName('iphoneRename');f.addRow(rename)
        f.addRow(QLabel('預設保留原始檔名，不刪除手機資料、不主動轉檔；同名不同內容續號保留。'))
        f.addRow(QLabel('僅匯入 USB 可讀媒體。iCloud 未下載原始檔可能無法讀取。'))
        b=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel);b.button(QDialogButtonBox.StandardButton.Ok).setText('開始匯入');b.accepted.connect(d.accept);b.rejected.connect(d.reject);f.addRow(b)
        if d.exec()!=QDialog.DialogCode.Accepted:return None
        try:
            if not path.text().strip():raise ValueError('請選擇目的資料夾')
            dst=reject_links(Path(path.text().strip()))
            if not dst.is_dir() or in_recovery(dst):raise ValueError('目的資料夾無效')
        except Exception as e:self.error(e);return None
        namer=self.naming_dialog() if rename.isChecked() else (lambda p,i,date:p.name)
        return (dst,rename.isChecked(),namer) if namer is not None else None
    def choose_organize_paths(self,paths):
        extensions={p.suffix.casefold() for p in paths}
        if len(extensions)<=1:return paths
        chosen=self.choose_import_extensions(extensions,title='整理副檔名')
        if not chosen:return []
        try:return select_organize_formats(paths,chosen)
        except Exception as e:self.error(e);return []
    def choose_import_extensions(self,extensions=None,*,title='匯入副檔名'):
        dialog=QDialog(self);dialog.setWindowTitle(title);layout=QVBoxLayout(dialog)
        layout.addWidget(QLabel("選擇要處理的檔案格式"))
        checks=[]
        for ext in sorted(MEDIA if extensions is None else extensions):
            check=QCheckBox(ext.upper() or "無副檔名",dialog);check.setChecked(True);layout.addWidget(check);checks.append((ext,check))
        all_box=QCheckBox("全選／取消全選",dialog);all_box.setChecked(True);layout.addWidget(all_box)
        all_box.toggled.connect(lambda on:[c.setChecked(on) for _,c in checks])
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept);buttons.rejected.connect(dialog.reject);layout.addWidget(buttons)
        if dialog.exec()!=QDialog.DialogCode.Accepted:return None
        return {ext for ext,c in checks if c.isChecked()}
    def import_zip(self):
        import datetime
        if self.busy:return self.error('請等待目前作業完成')
        logging.info('Takeout UI: choose archives')
        try:
            files,_=QFileDialog.getOpenFileNames(self,'選擇 Google Takeout ZIP','','ZIP (*.zip)',options=QFileDialog.Option.DontUseNativeDialog)
        except Exception as exc:
            logging.exception('Takeout archive selection failed');return self.error(exc)
        if not files:return
        logging.info('Takeout UI: selected %d archives',len(files))
        dst=self.destination()
        if dst is None:return
        namer=self.naming_dialog()
        if namer is None:return
        restore=QMessageBox.question(self,'Takeout metadata','是否將 JSON 拍攝日期及 GPS 補寫到缺少對應資訊的 JPEG 副本？\n原始 ZIP 不變；HEIC／MOV 等格式不回寫。',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)==QMessageBox.StandardButton.Yes
        ws=TakeoutWorkspace(files,timezone=datetime.timezone(datetime.timedelta(hours=8)));self.stage=ws
        def cleanup():ws.__exit__(None,None,None);self.stage=None
        def ready(w):
            logging.info('Takeout UI: staging complete, %d media',len(w.items))
            self.copy_plan([i.path for i in w.items],dst,namer,{i.path:i for i in w.items},{i.path:str(Path(i.logical_path).parent) for i in w.items},cleanup,restore_metadata=restore)
        logging.info('Takeout UI: dispatch staging')
        self.begin(ws.__enter__,ready,cleanup)
    def import_folder(self):
        sources=[]
        while True:
            src=QFileDialog.getExistingDirectory(self,'選擇來源資料夾',str(sources[-1]) if sources else '')
            if not src:return
            source=Path(src)
            if source not in sources:sources.append(source)
            answer=QMessageBox.question(self,'來源資料夾',f'已選擇 {len(sources)} 個來源。繼續加入其他資料夾？',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.No)
            if answer==QMessageBox.StandardButton.Cancel:return
            if answer!=QMessageBox.StandardButton.Yes:break
        dst=self.destination()
        if dst is None:return
        namer=self.naming_dialog()
        if namer is None:return
        extensions=self.choose_import_extensions()
        if not extensions:return
        cancel=threading.Event();progress=[(0,0,None)]
        def report(n,total,path):progress[0]=(n,total,path)
        def scanned(v):
            if cancel.is_set():return
            if not v:return self.error("沒有符合所選副檔名的檔案")
            self.copy_plan(v,dst,namer)
        self._rename_work(lambda:scan_import_sources(sources,dst,extensions,cancel=cancel,progress=report),scanned,"掃描匯入來源…",control=(cancel,progress))
    def edit_capture_date(self):
        paths=self.selected()
        if not paths:return self.error('請先選取 JPEG 照片')
        if any(p.suffix.lower() not in ('.jpg','.jpeg') for p in paths):return self.error('本版只支援 JPEG 寫入，請勿混選其他格式')
        value,ok=QInputDialog.getText(self,'修改拍攝日期（原地更新）','YYYY:MM:DD HH:MM:SS',text=datetime.datetime.now().strftime('%Y:%m:%d %H:%M:%S'))
        if not ok:return
        try:value=normalized_date(value)
        except Exception as e:return self.error(e)
        def planned(rows):
            if not self.preview(['原始照片','原拍攝日期','新拍攝日期'],[(p,old or '未知',value) for p,_,_,old in rows],'JPEG 日期修改預覽','確認後直接更新原始 JPEG；保留檔名及資料夾，不重新壓縮。成功不產生副本；失敗可能保留復原暫存。'):return
            cancel=threading.Event();progress=[(0,len(rows),None)]
            def report(n,total,p):progress[0]=(n,total,p)
            def execute():
                if not self.media_pool.waitForDone(15000):raise OSError('影像讀取尚未停止，未修改照片')
                return apply_dates(rows,value,cancel=cancel,progress=report)
            def finished(result):
                done,error=result;index_errors=[]
                for p,h,changed in done:
                    if changed:
                        try:
                            self.db.register_photo(p,sha256=h)
                            st=p.stat();self.file_stats[str(p)]=(st.st_size,st.st_mtime)
                        except Exception as e:index_errors.append(f'{p}: {e}')
                self.detail_epoch+=1;self.selection_epoch+=1
                self.refresh_details(clear_metadata=True);self.selection_changed()
                message=f'已驗證 {len(done)} / {len(rows)} 張；原地更新 {sum(changed for _,_,changed in done)} 張。'
                if error or index_errors:self.error(message+'\n'+'\n'.join(([error] if error else [])+index_errors[:10]))
                else:QMessageBox.information(self,'日期修改完成',message)
            self._rename_work(execute,finished,'正在原地更新拍攝日期…',control=(cancel,progress))
        self._rename_work(lambda:plan_dates(paths,value),planned,'正在驗證 JPEG 拍攝日期…')
    def backup_folder(self):
        if self.busy:return self.error('請等待目前作業完成')
        # Use the Qt picker for backup only, avoiding first-use Windows shell
        # integration. Stage markers help localize any remaining native crash.
        logging.info('Backup UI: choose source')
        try:
            options=QFileDialog.Option.ShowDirsOnly|QFileDialog.Option.DontUseNativeDialog
            source=QFileDialog.getExistingDirectory(self,'備份來源資料夾',str(self.folder),options=options)
            if not source:return
            logging.info('Backup UI: choose destination')
            destination=QFileDialog.getExistingDirectory(self,'備份目的資料夾','',options=options)
            if not destination:return
        except Exception as exc:
            logging.exception('Backup folder selection failed');return self.error(exc)
        logging.info('Backup UI: confirmation')
        msg=f'來源：{source}\n目的：{destination}\n\n單向備份，保留相對路徑；相同內容略過，同名不同內容保留兩份。\n不修改來源、不覆寫或刪除目的端既有檔案。'
        if QMessageBox.question(self,'資料夾備份',msg)!=QMessageBox.StandardButton.Yes:return
        cancel=threading.Event();progress=[('掃描來源',0,0,None)]
        def report(phase,n,total,path):progress[0]=(phase,n,total,path)
        def finished(result):
            details=f'新複製：{result.copied:,}（其中保留新版本 {result.versioned:,}）\n相同略過：{result.identical:,}\n失敗：{len(result.errors):,}'
            details+=f'\n\n掃描：{result.scan_seconds:.1f} 秒｜比對及備份：{result.transfer_seconds:.1f} 秒\n總耗時：{result.elapsed_seconds:.1f} 秒｜新複製：{result.copied_bytes/1048576:,.1f} MiB'
            if result.stopped:details+='\n'+result.stopped
            if result.errors:
                details+='\n\n'+ '\n'.join(f'{p}：{reason}' for p,reason in result.errors[:10])+'\n詳細錯誤已寫入操作日誌。'
            logging.info('Backup UI: result dialog')
            QMessageBox.information(self,'備份結果',details)
        def execute():
            logging.info('Backup worker: started')
            return backup(source,destination,cancel=cancel,phase_progress=report,excluded=(STATE,))
        logging.info('Backup UI: dispatch worker')
        self._rename_work(execute,finished,'資料夾備份中…',control=(cancel,progress))
    def sync(self):
        if self.busy:return self.error('請等待目前作業完成')
        logging.info('Sync UI: choose source')
        try:
            options=QFileDialog.Option.ShowDirsOnly|QFileDialog.Option.DontUseNativeDialog
            a=QFileDialog.getExistingDirectory(self,'同步左側資料夾',str(self.folder),options=options)
            if not a:return
            logging.info('Sync UI: choose destination')
            b=QFileDialog.getExistingDirectory(self,'同步右側資料夾','',options=options)
            if not b:return
        except Exception as exc:
            logging.exception('Sync folder selection failed');return self.error(exc)
        cancel=threading.Event();progress=[('同步預檢',0,0,None)]
        def report(*v):progress[0]=v
        def plan():
            logging.info('Sync worker: validate roots and scan')
            state=STATE.resolve()
            for p in (Path(a),Path(b)):
                if in_recovery(p):raise ValueError('禁止同步復原區')
                root=p.resolve()
                if root==state or root in state.parents or state in root.parents:raise ValueError('同步資料夾不可包含軟體的內部操作紀錄')
            manager=FolderSyncManager(Path(a),Path(b),self.engine)
            return manager,manager.preview_supplement(cancel=cancel,progress=report)
        def planned(value):
            if cancel.is_set():return
            manager,rows=value
            from collections import Counter
            counts=Counter(r[1] for r in rows)
            labels={'TO_RIGHT':'補充至右側','TO_LEFT':'補充至左側','CONFLICT':'同名異內容：保留兩側','IDENTICAL':'相同：略過'}
            notice=f'左→右 {counts["TO_RIGHT"]:,}｜右→左 {counts["TO_LEFT"]:,}｜相同 {counts["IDENTICAL"]:,}｜衝突 {counts["CONFLICT"]:,}。不刪除、不覆寫。'
            logging.info('Sync UI: preview ready (%d rows)',len(rows))
            if not self.preview(['相對路徑','操作'],[(r[0],labels.get(r[1],r[1])) for r in rows],'雙向差異預覽',notice):return
            if not counts['TO_RIGHT'] and not counts['TO_LEFT']:
                QMessageBox.information(self,'同步結果','沒有缺漏檔案；同名異內容保留兩側。');return
            transfer_cancel=threading.Event();progress[0]=('重新驗證預覽',0,0,None)
            def execute():
                logging.info('Sync worker: execute approved supplement')
                return manager.execute_supplement(rows,cancel=transfer_cancel,progress=report)
            def finished(batch):
                logging.info('Sync UI: result (%d copied)',len(batch.actions))
                QMessageBox.information(self,'同步完成',f'已補充 {len(batch.actions):,} 個檔案；無刪除、無覆寫。')
            self._rename_work(execute,finished,'安全同步中…',control=(transfer_cancel,progress))
        self._rename_work(plan,planned,'同步差異掃描中…',control=(cancel,progress))
    def closeEvent(self,e):
        if self.busy:
            e.ignore()
            if self.usb_cancel is not None:self.cancel_usb();return
            return self.error('安全操作進行中，請等待完成再關閉。')
        self._leave_catalog_search();self.close_viewer();self.video_thumb.cancel();self.timer.stop();self.selection_timer.stop();self.result_timer.stop();self.media_pool.clear();self.media_pool.waitForDone();self.pool.clear();self.pool.waitForDone();self.usb_pool.clear();self.usb_pool.waitForDone();self.thumb_cache.close();self.db.close();e.accept()

def main():
    STATE.mkdir(parents=True,exist_ok=True)
    logging.basicConfig(filename=STATE/'r14.log',level=logging.INFO,encoding='utf-8',format='%(asctime)s %(levelname)s %(message)s')
    crash_file=open(STATE/'r14_crash.log','a',encoding='utf-8')
    faulthandler.enable(crash_file)
    def log_exception(t,v,tb):
        logging.error('Unhandled exception',exc_info=(t,v,tb))
        if '--smoke' in sys.argv and sys.stderr is not None:traceback.print_exception(t,v,tb,file=sys.stderr)
    sys.excepthook=log_exception
    app=QApplication(sys.argv);app.setStyle('Fusion');
    dialog_chrome=install_dialog_chrome(app)
    bundled=ASSETS/'NotoSansTC-Regular.ttf'
    font_id=QFontDatabase.addApplicationFont(str(bundled)) if bundled.exists() else -1
    bundled_families=QFontDatabase.applicationFontFamilies(font_id) if font_id>=0 else []
    if '--smoke' in sys.argv:
        assert bundled_families, 'Bundled CJK font missing or invalid'
        raw=QRawFont(str(bundled),13)
        print('Raw font valid:',raw.isValid(),'glyphs:',raw.glyphIndexesForString('檔案編輯檢視關閉'),flush=True)
        assert raw.isValid() and all(raw.glyphIndexesForString('檔案編輯檢視關閉')), 'Bundled font file glyph check failed'
        print('Qt platform:',app.platformName(),'registered families:',bundled_families,flush=True)
    for family in (*bundled_families,'Microsoft JhengHei UI','Microsoft JhengHei','Noto Sans CJK TC','Noto Sans TC','Microsoft YaHei UI','MingLiU'):
        if family in QFontDatabase.families() and all(QFontMetrics(QFont(family)).inFontUcs4(ord(c)) for c in '檔案編輯檢視關閉'):
            app.setFont(QFont(family,10));break
    if bundled_families:
        selected=QFont(bundled_families[0],10); selected.setStyleName('Regular'); app.setFont(selected)
    if '--smoke' in sys.argv:
        assert all(QRawFont.fromFont(app.font()).glyphIndexesForString('檔案編輯檢視關閉')), 'Selected font glyph check failed'
    app.setApplicationName('PHOTO_MANAGER_V23');app.setApplicationDisplayName(PRODUCT_NAME);app.setApplicationVersion(VERSION);app.setWindowIcon(QIcon(str(ASSETS/'app.ico')))
    try:lock_manager=PrivacyLockManager(STATE/'privacy_lock.json')
    except ValueError as exc:
        QMessageBox.critical(None,'密碼鎖',str(exc));return 1
    if lock_manager.should_prompt_on_startup():
        if NonBypassableLockDialog(lock_manager,startup=True).exec()!=QDialog.DialogCode.Accepted:return 0
    from PySide6.QtCore import QLockFile
    from folder_move_dev13 import _read_intent,recover_folder_move
    instance_lock=QLockFile(str(STATE/'prismora.instance.lock'))
    instance_lock.setStaleLockTime(0)
    if not instance_lock.tryLock(0):
        QMessageBox.warning(None,'PRISMORA','已有相同資料庫的程式執行中，請先關閉。')
        return 1
    try:
        with CatalogDatabase(STATE/'catalog.sqlite') as db:
            if _read_intent(db) is not None:
                if QMessageBox.question(None,'資料夾安全復原','偵測到未完成的資料夾移動。核對來源與目的後復原至原始位置？拒絕將關閉程式。',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return 1
                recover_folder_move(db,protected=(STATE,))
            from indexed_folder_recycle import list_archives,reconcile_archive
            pending=list_archives(db,pending_only=True)
            if pending:
                if QMessageBox.question(None,'資料夾回收復原','發現未結案索引封存。是否核對原資料夾？若資料夾已消失，保留封存並標記未確認，不重新回收。',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return 1
                for record in pending:
                    state=reconcile_archive(db,record['token'],protected=(STATE,))
                    if state=='MISSING_UNCONFIRMED':
                        QMessageBox.warning(None,'回收狀態未確認','原資料夾不存在；索引已保留於封存。請檢查 Windows 回收筒及原磁碟。'+chr(10)+record['source'])
            organize_report=reconcile_organize_metadata(db,STATE/'operations'/'organize_history')
            path_report=reconcile_organize_metadata(db,STATE/'catalog_path_history')
            duplicate_report=reconcile_duplicate_metadata(db,STATE/'operations'/'duplicate_history')
            startup_warnings=organize_report['warnings']+path_report['warnings']+duplicate_report['warnings']
            if startup_warnings:
                QMessageBox.warning(None,'照片 Metadata 復原待核對','部分整理／改名／移動紀錄無法安全自動對帳；所有原始檔與資料庫紀錄均保留。請勿清空復原區。'+chr(10)+chr(10)+chr(10).join(startup_warnings[:8]))
    except Exception as exc:
        QMessageBox.critical(None,'安全復原停止',str(exc))
        return 1
    w=Browser(lock_manager);w.place_startup_window();w.showMaximized()
    if '--smoke' in sys.argv:
        import tempfile
        with tempfile.TemporaryDirectory(prefix='pm_gui_smoke_') as d:
            from gui_qa import verify_chrome, verify_dialog_chrome, verify_window_placement
            app.processEvents()
            assert w.isMaximized() and not w.isFullScreen(), 'Browser must start maximized, not fullscreen'
            assert w.menuBar().isVisible(), 'Startup menu must remain visible'
            print('Browser startup maximized with menus PASS',flush=True)
            # Chrome QA requires a normal window for its resize and maximize/restore checks.
            w.showNormal();app.processEvents()
            verify_window_placement(w,app)
            verify_chrome(w,app,Path(os.environ.get('PM_QA_OUTPUT',d)))
            verify_dialog_chrome(w,app)
            about=create_about(w)
            about.show();app.processEvents()
            assert PRODUCT_NAME in w.windowTitle() and 'Beta' in w.windowTitle()
            assert not w.title_logo.pixmap().isNull()
            assert w.brand_title.isVisible() and 'Beta' in w.brand_title.text()
            assert about.findChild(QLabel,'productName').text()==PRODUCT_NAME
            assert not about.findChild(QLabel,'brandLogo').pixmap().isNull()
            assert about.findChild(QLabel,'aboutVersion').text()=='V'+app.applicationVersion()
            assert about.findChild(QLabel,'aboutBuild').text()=='Build '+BUILD
            assert about.findChild(QLabel,'aboutDate').text()=='建置日期：'+BUILD_DATE
            assert about.findChild(QLabel,'aboutCommit').text()=='Commit '+BUILD_COMMIT
            assert BUILD in w.windowTitle() and BUILD in w.brand_title.text()
            if os.environ.get('GITHUB_ACTIONS'):
                assert BUILD_COMMIT==os.environ['GITHUB_SHA']
                assert BUILD==f"B{os.environ['GITHUB_RUN_NUMBER']}.{os.environ['GITHUB_RUN_ATTEMPT']}"
                assert BUILD_DATE!='尚未建置'
            assert about.grab().save(str(Path(os.environ.get('PM_QA_OUTPUT',d))/'about.png'))
            about.accept()
            print('PRISMORA brand/logo/Beta/About smoke PASS')
            assert w.info_tabs.count()==4;assert callable(w.open_favorites);assert callable(w.preview), 'Operation preview must not be shadowed by image label'
            assert callable(w.import_iphone); assert [a.text() for a in w.menuBar().actions()]==['檔案','檢視','編輯','工具','整理','說明']; assert '大圖' in w.commands; assert 'QListWidget::item:selected' in w.gallery.styleSheet()
            assert any('iPhone USB' in a.text() for a in w.menuBar().actions() if a.menu() for a in a.menu().actions())
            tools_menu=next(a.menu() for a in w.menuBar().actions() if a.text()=='工具')
            assert all(w.commands[n] in tools_menu.actions() for n in ('批次重新命名','影像編輯器','資料夾備份'))
            organize_menu=next(a.menu() for a in w.menuBar().actions() if a.text()=='整理')
            assert all(w.commands[n] in organize_menu.actions() for n in ('批次改名與歸檔…','修改 JPEG 拍攝日期…','重複照片檢查'))
            assert w.commands['批次重新命名'] not in organize_menu.actions()
            toolbar=next(t for t in w.findChildren(QToolBar) if t.windowTitle()=='快速工具列')
            for label in ('批次重新命名','批次改名與歸檔…'):
                action=w.commands[label]
                assert toolbar.actions().count(action)==1 and not action.icon().isNull()
                assert toolbar.widgetForAction(action).defaultAction() is action
            assert w.commands['批次重新命名'] is not w.commands['批次改名與歸檔…']
            context=w.make_context_menu()
            assert all(w.commands[label] in context.actions() for label in ('批次重新命名','全選','刪除'))
            context.deleteLater()
            from workflow_gui_qa import verify_thumbnail_shortcuts
            verify_thumbnail_shortcuts(w,app)
            from search_gui_qa import verify_search
            verify_search(w,app,d)
            from rename_gui_qa import verify_batch_rename
            verify_batch_rename(w,app,d,globals())
            assert w.timer.isActive(),"Rename QA must restore media scheduler"
            from delete_gui_qa import verify_delete
            verify_delete(w,app,d,globals())
            assert w.timer.isActive(),"Delete QA must restore media scheduler"
            from workflow_gui_qa import verify_details_view
            verify_details_view(w,app,d)
            from workflow_gui_qa import verify_folder_context
            verify_folder_context(w,app,d)
            from workflow_gui_qa import verify_modeless_viewer
            verify_modeless_viewer(w,app,d)
            from workflow_gui_qa import verify_external_editor
            verify_external_editor(w,app,d)
            from workflow_gui_qa import verify_workflow, verify_native_capture, verify_archive_dialog
            verify_archive_dialog(w,app,d)
            if os.environ.get('PM_QA_OUTPUT'):
                import json
                evidence={'build': BUILD, 'commit': BUILD_COMMIT, 'build_date': BUILD_DATE, 'frozen': bool(getattr(sys,'frozen',False)), 'archive_gui': 'PASS'}
                (Path(os.environ['PM_QA_OUTPUT'])/'build_identity.json').write_text(json.dumps(evidence),encoding='utf-8')
            verify_workflow(w,app,d)
            if os.name=='nt':verify_native_capture(w,app,d,Path(os.environ.get('PM_QA_OUTPUT',d)))
            p=Path(d)/'preview.jpg';Image.new('RGB',(80,60),'red').save(p)
            from image_editor import ImageEditorEngine, ImageEditorWindow
            engine=ImageEditorEngine();engine.load_image(p);before=p.read_bytes();edit_window=ImageEditorWindow(engine)
            edit_window.show();app.processEvents()
            edit_window.findChild(QPushButton,'rotateRight').click();assert engine.base_image.size==(60,80)
            assert engine.undo();assert engine.base_image.size==(80,60);edit_window.refresh_canvas()
            edit_window.findChild(QPushButton,'cropImage').click();assert engine.active_tool=='crop'
            assert edit_window.transform_base(engine.crop_image,10,10,60,50);assert engine.base_image.size==(50,40)
            assert engine.undo();assert engine.base_image.size==(80,60);assert p.read_bytes()==before
            arrow=engine.add_object('arrow',10,20,15,8);edit_window.refresh_canvas()
            edit_window.findChild(QPushButton,'rotateRight').click();assert engine.base_image.size==(60,80)
            assert (arrow.x,arrow.y,arrow.width,arrow.height)==(39,10,-8,15)
            assert edit_window.transform_base(engine.crop_image,2,3,50,70);assert (arrow.x,arrow.y)==(37,7)
            assert engine.undo();assert engine.undo();assert engine.objects[0].obj_id==arrow.obj_id
            assert engine.base_image.size==(80,60);assert p.read_bytes()==before
            assert all(name in w.commands for name in ('指定視窗擷取','指定控制項擷取','自動捲動長圖擷取'))
            print('Annotated editor geometry and window capture menu smoke PASS')
            edit_window.close()
            lock=PrivacyLockManager(Path(d)/'lock_test.json');lock.enable_lock('SmokeOnly123',60)
            w.privacy.manager=w.lock_manager=lock
            def verify_locked():
                dialog=w.privacy.dialog
                assert dialog and lock.state.locked and not w.isVisible()
                dialog.reject();assert dialog.isVisible()
                dialog.pwd_input.setText('wrong');dialog._try_unlock();assert lock.state.locked and not w.isVisible()
                dialog.pwd_input.setText('SmokeOnly123');dialog._try_unlock()
            # Capture failures inside the timer and always release the test lock.
            failures=[]
            def lock_test():
                try:verify_locked()
                except Exception as exc:
                    failures.append(exc);lock.unlock('SmokeOnly123');w.privacy.dialog.accept()
            QTimer.singleShot(100,lock_test);w.privacy.lock()
            assert not failures and not lock.state.locked and w.isVisible()
            persisted=PrivacyLockManager(Path(d)/'lock_test.json');assert persisted.should_prompt_on_startup() and persisted.state.locked
            assert lock.disable_lock('SmokeOnly123');print('Privacy lock smoke PASS')
            assert not w.cached_thumbnail(p,64).isNull();editor=RuleEditor(w,NamingPresets(Path(d)/'presets.json'),[{'kind':'prefix','value':'Test_'}],p);assert 'Test_preview.jpg' in editor.preview.text();editor.close();assert w.naming_dialog(smoke=True)(p,0,None).replace('\\','/').startswith('Family/Trip/2024/Smoke_');v=Viewer([p],0,w);v.show();app.processEvents();assert v.isFullScreen();v.film_toggle.setChecked(False);app.processEvents();assert not v.film.isVisible();v.film_toggle.setChecked(True);app.processEvents();assert v.film.isVisible();assert v.grab().save(str(Path(os.environ.get('PM_QA_OUTPUT',d))/'viewer_fullscreen.png'));QTimer.singleShot(1200,v.accept);QTimer.singleShot(1800,app.quit);return app.exec()
    return app.exec()
if __name__=='__main__':sys.exit(main())
