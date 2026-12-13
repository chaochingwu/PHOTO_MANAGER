"""Ordered naming rule editor with preview and named presets."""
from pathlib import Path
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QComboBox,QPushButton,QTableWidget,QTableWidgetItem,QLabel,QDialogButtonBox,QInputDialog,QMessageBox,QHeaderView)
from naming import validate_rules,preview_name
LABELS={'prefix':'加前綴','suffix':'加後綴','replace':'尋找取代','regex':'正規表示式','number':'流水號','insert':'插入文字','delete':'刪除文字','move':'移動文字','upper':'大寫','lower':'小寫'}
PARAMS={'prefix':{'value':''},'suffix':{'value':''},'replace':{'old':'IMG','value':'Photo'},'regex':{'pattern':r'\d+','value':'X'},'number':{'start':1,'step':1,'width':3},'insert':{'position':0,'value':''},'delete':{'position':0,'count':1},'move':{'position':0,'count':1,'target':2},'upper':{},'lower':{}}
FIELDS={'value':'文字','old':'尋找','pattern':'正規式','start':'起始值','step':'間隔','width':'位數','position':'起始位置（從0計）','count':'字元數','target':'移動至（從0計）'}
class RuleEditor(QDialog):
    def __init__(self,parent,store,rules,sample):
        super().__init__(parent);self.setWindowTitle('進階命名規則鏈');self.resize(840,520);self.store=store;self.rules=validate_rules(rules);self.sample=Path(sample);l=QVBoxLayout(self)
        l.addWidget(QLabel('按順序執行規則；只改名稱，不改影像內容。範本保存規則鏈。'))
        bar=QHBoxLayout();l.addLayout(bar);self.kind=QComboBox()
        for k,label in LABELS.items():self.kind.addItem(label,k)
        bar.addWidget(self.kind)
        for title,fn in [('加入',self.add),('編輯',self.edit),('移除',self.remove),('上移',lambda:self.move(-1)),('下移',lambda:self.move(1)),('載入範本',self.load),('儲存範本',self.save)]:
            b=QPushButton(title);b.clicked.connect(fn);bar.addWidget(b)
        self.table=QTableWidget(0,2);self.table.setHorizontalHeaderLabels(['規則','參數']);self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows);self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection);self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers);self.table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch);self.table.cellDoubleClicked.connect(lambda *_:self.edit());l.addWidget(self.table)
        self.preview=QLabel();self.preview.setWordWrap(True);l.addWidget(self.preview);btn=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel);btn.accepted.connect(self.accept_checked);btn.rejected.connect(self.reject);l.addWidget(btn);self.refresh()
    def params(self,kind,initial):
        r={'kind':kind}
        for k,default in PARAMS[kind].items():
            v=initial.get(k,default)
            if isinstance(default,int):v,ok=QInputDialog.getInt(self,LABELS[kind],FIELDS[k],int(v),1 if k in ('step','width') else 0,12 if k=='width' else 1000000)
            else:v,ok=QInputDialog.getText(self,LABELS[kind],FIELDS[k],text=str(v))
            if not ok:return None
            r[k]=v
        try:return validate_rules([r])[0]
        except Exception as e:QMessageBox.warning(self,'規則無效',str(e));return None
    def add(self):
        r=self.params(self.kind.currentData(),{})
        if r:self.rules.append(r);self.refresh(len(self.rules)-1)
    def edit(self):
        i=self.table.currentRow()
        if i>=0:
            r=self.params(self.rules[i]['kind'],self.rules[i])
            if r:self.rules[i]=r;self.refresh(i)
    def remove(self):
        i=self.table.currentRow()
        if i>=0:self.rules.pop(i);self.refresh(max(0,i-1))
    def move(self,d):
        i=self.table.currentRow();j=i+d
        if i>=0 and 0<=j<len(self.rules):self.rules[i],self.rules[j]=self.rules[j],self.rules[i];self.refresh(j)
    def refresh(self,i=0):
        self.table.setRowCount(len(self.rules))
        for n,r in enumerate(self.rules):
            self.table.setItem(n,0,QTableWidgetItem(LABELS[r['kind']]));self.table.setItem(n,1,QTableWidgetItem('；'.join(f'{FIELDS.get(k,k)}：{v}' for k,v in r.items() if k!='kind')))
        if self.rules:self.table.selectRow(min(i,len(self.rules)-1))
        try:self.preview.setText(f'範例：{self.sample.name} → {preview_name(self.sample,self.rules)}')
        except Exception as e:self.preview.setText('預覽錯誤：'+str(e))
    def accept_checked(self):
        try:validate_rules(self.rules);preview_name(self.sample,self.rules)
        except Exception as e:return QMessageBox.warning(self,'規則無效',str(e))
        self.accept()
    def load(self):
        try:
            data=self.store.load()
            if not data:return QMessageBox.information(self,'範本','尚未儲存範本')
            name,ok=QInputDialog.getItem(self,'載入範本','選擇範本',sorted(data),0,False)
            if ok:self.rules=data[name];self.refresh()
        except Exception as e:QMessageBox.warning(self,'載入失敗',str(e))
    def save(self):
        try:
            name,ok=QInputDialog.getText(self,'儲存範本','名稱')
            if not ok:return
            if name in self.store.load() and QMessageBox.question(self,'覆寫範本','確定更新同名範本？')!=QMessageBox.StandardButton.Yes:return
            self.store.save(name,self.rules)
        except Exception as e:QMessageBox.warning(self,'儲存失敗',str(e))
