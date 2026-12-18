"""Bounded live preview; actual collision and destination approval stay in Browser.apply_rename."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog,QHBoxLayout,QVBoxLayout,QFormLayout,QLineEdit,QSpinBox,QComboBox,QLabel,QTableWidget,QTableWidgetItem,QAbstractItemView,QDialogButtonBox)
from batch_rename_rules import render_stem

class BatchRenameDialog(QDialog):
    def __init__(self,parent,paths):
        super().__init__(parent)
        self.paths=tuple(paths);self.setWindowTitle('批次重新命名 - PRISMORA');self.resize(960,520)
        self.setObjectName('batchRenameRules')
        root=QVBoxLayout(self);row=QHBoxLayout();root.addLayout(row,1);left=QFormLayout();row.addLayout(left,2)
        self.template=QLineEdit('*_%N');self.template.setObjectName('renameTemplate');left.addRow('命名規則',self.template)
        hint=QLabel('* 原檔名｜%N 流水號｜%D 日期\n可自由組合前綴、後綴與原檔名；副檔名保留。');hint.setWordWrap(True);left.addRow(hint)
        self.start=QSpinBox();self.start.setRange(0,999999999);self.start.setValue(1);left.addRow('起始流水號',self.start)
        self.digits=QSpinBox();self.digits.setRange(1,9);self.digits.setValue(3);left.addRow('流水號位數',self.digits)
        self.date_mode=QComboBox();self.date_mode.addItems(['指定日期','照片拍攝日期（需讀取）']);left.addRow('日期來源',self.date_mode)
        self.date=QLineEdit();self.date.setPlaceholderText('YYYY-MM-DD');left.addRow('指定日期',self.date)
        self.note=QLabel();self.note.setWordWrap(True);left.addRow(self.note)
        self.table=QTableWidget(0,2);self.table.setObjectName('renameLivePreview');self.table.setHorizontalHeaderLabels(['原檔名','新檔名']);self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers);self.table.horizontalHeader().setStretchLastSection(True);row.addWidget(self.table,5)
        root.addWidget(QLabel(f'已選 {len(paths):,} 個檔案｜即時範例前 50 筆；下一步檢查全部檔名與衝突，不直接執行。'))
        self.buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel);self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText('檢查並預覽');self.buttons.accepted.connect(self.accept);self.buttons.rejected.connect(self.reject);root.addWidget(self.buttons)
        for signal in (self.template.textChanged,self.start.valueChanged,self.digits.valueChanged,self.date_mode.currentIndexChanged,self.date.textChanged):signal.connect(self.refresh)
        self.refresh()
    def options(self):return (self.template.text(),self.start.value(),self.digits.value(),self.date.text().strip(),self.date_mode.currentIndex()==1)
    def refresh(self,*_):
        template,start,digits,date,capture=self.options();use_date='%D' in template
        self.date_mode.setEnabled(use_date);self.date.setEnabled(use_date and not capture)
        self.table.setRowCount(min(50,len(self.paths)));valid=bool(self.paths)
        for i,p in enumerate(self.paths[:50]):
            try:
                # Final approval uses the capture date or the explicit unknown-date marker.
                stem=render_stem(p,template,start+i,digits,date,preview_capture=capture and use_date)
                name=stem+p.suffix
            except ValueError as e:name=str(e);valid=False
            for j,text in enumerate((p.name,name)):self.table.setItem(i,j,QTableWidgetItem(text))
        self.note.setText('將在背景讀取拍攝日期；缺少或無效日期以 Unknown_Date 命名，繼續處理，不猜填。' if capture and use_date else '一般改名不讀取照片內容。')
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(valid)
