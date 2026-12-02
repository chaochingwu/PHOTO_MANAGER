from pathlib import Path
import sys
from PySide6.QtCore import Qt, QDir, QSize
from PySide6.QtGui import QPixmap, QAction
from PySide6.QtWidgets import (QApplication,QMainWindow,QSplitter,QTreeView,QFileSystemModel,QListWidget,QListWidgetItem,QLabel,QFileDialog,QMenu)
EXT={'.jpg','.jpeg','.png','.bmp','.webp','.gif','.tif','.tiff','.heic','.mov','.mp4'}
class Browser(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('PHOTO_MANAGER V2.3')
        self.resize(1280,800)
        self.model=QFileSystemModel(self)
        self.model.setFilter(QDir.Filter.AllDirs|QDir.Filter.NoDotAndDotDot)
        self.model.setRootPath('')
        self.tree=QTreeView()
        self.tree.setModel(self.model)
        for i in range(1,4): self.tree.hideColumn(i)
        self.grid=QListWidget()
        self.grid.setViewMode(QListWidget.ViewMode.IconMode)
        self.grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.grid.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.grid.setIconSize(QSize(144,144))
        self.preview=QLabel('選擇照片')
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumWidth(240)
        self.preview.setWordWrap(True)
        split=QSplitter()
        for w in (self.tree,self.grid,self.preview): split.addWidget(w)
        split.setSizes([230,780,270])
        self.setCentralWidget(split)
        self.tree.clicked.connect(lambda idx:self.load(Path(self.model.filePath(idx))))
        self.grid.currentItemChanged.connect(self.show_preview)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self.context)
        menu=self.menuBar().addMenu('檔案')
        menu.addAction('開啟資料夾',self.choose)
        self.menuBar().addMenu('檢視').addAction('重新整理',lambda:self.load(self.folder))
        self.folder=Path.home()
        self.load(self.folder)
    def choose(self):
        p=QFileDialog.getExistingDirectory(self,'選擇資料夾',str(self.folder))
        if p:self.load(Path(p))
    def load(self,folder):
        self.folder=folder
        self.grid.clear()
        try:
            for p in sorted(folder.iterdir(),key=lambda p:p.name.casefold()):
                if not p.is_file() or p.suffix.lower() not in EXT:continue
                item=QListWidgetItem(p.name)
                item.setData(Qt.ItemDataRole.UserRole,str(p))
                self.grid.addItem(item)
            self.statusBar().showMessage(f'{folder} | {self.grid.count()} 個媒體檔案')
        except OSError as e:self.statusBar().showMessage(str(e))
    def show_preview(self,item,previous=None):
        self.preview.clear()
        if item is None:return
        p=item.data(Qt.ItemDataRole.UserRole)
        pix=QPixmap(p)
        if pix.isNull():self.preview.setText(p)
        else:self.preview.setPixmap(pix.scaled(self.preview.size(),Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
    def context(self,pos):
        item=self.grid.itemAt(pos)
        if item is None:return
        menu=QMenu(self)
        menu.addAction('複製路徑',lambda:QApplication.clipboard().setText(item.data(Qt.ItemDataRole.UserRole)))
        menu.exec(self.grid.mapToGlobal(pos))
if __name__=='__main__':
    app=QApplication(sys.argv)
    window=Browser()
    window.show()
    sys.exit(app.exec())
