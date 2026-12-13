"""Read-only details view. All disk reads are scheduled by the browser, not Qt paint."""
from pathlib import Path
from datetime import datetime
from PySide6.QtCore import Qt,QAbstractTableModel,QModelIndex,QSortFilterProxyModel,QItemSelection,QItemSelectionModel
from PySide6.QtWidgets import QTableView,QAbstractItemView,QHeaderView,QMenu

HEADERS=('名稱','類型','大小','拍攝日期','修改日期','尺寸')

class DetailModel(QAbstractTableModel):
    def __init__(self,parent=None):
        super().__init__(parent);self.paths=[];self.stats={};self.metadata={};self.rows={};self.names=[];self.exts=[];self.name_keys=[];self.path_keys=[]
    def reset_rows(self,paths,stats,*,clear_metadata=False):
        self.beginResetModel();self.paths=list(paths);self.stats=stats;self.rows={p:i for i,p in enumerate(self.paths)}
        parsed=[Path(p) for p in self.paths];self.names=[p.name for p in parsed];self.exts=[p.suffix.upper().lstrip('.') for p in parsed];self.name_keys=[n.casefold() for n in self.names];self.path_keys=[str(p).casefold() for p in self.paths]
        if clear_metadata:self.metadata={}
        else:self.metadata={p:v for p,v in self.metadata.items() if p in self.rows}
        self.endResetModel()
    def rowCount(self,parent=QModelIndex()):return 0 if parent.isValid() else len(self.paths)
    def columnCount(self,parent=QModelIndex()):return 0 if parent.isValid() else len(HEADERS)
    def headerData(self,section,orientation,role=Qt.ItemDataRole.DisplayRole):
        if role==Qt.ItemDataRole.DisplayRole and orientation==Qt.Orientation.Horizontal and 0<=section<len(HEADERS):return HEADERS[section]
        return None
    def raw(self,row,col):
        if col==0:return self.name_keys[row]
        if col==1:return self.exts[row]
        p=self.paths[row]
        if col==2:return self.stats.get(p,(-1,-1))[0]
        if col==4:return self.stats.get(p,(-1,-1))[1]
        m=self.metadata.get(p,{})
        date=m.get('capture_date','')
        if date=='Unknown_Date':date=''
        date=date[:10].replace(':','-')+date[10:] if date else ''
        w,h=m.get('width'),m.get('height')
        return date if col==3 else (w or 0)*(h or 0)
    def data(self,index,role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0<=index.row()<len(self.paths):return None
        r,c=index.row(),index.column();p=self.paths[r];m=self.metadata.get(p)
        if role==Qt.ItemDataRole.UserRole or role==Qt.ItemDataRole.ToolTipRole:return p
        if role==Qt.ItemDataRole.TextAlignmentRole and c==2:return int(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
        if role!=Qt.ItemDataRole.DisplayRole:return None
        if c==0:return self.names[r]
        if c==1:return self.raw(r,c) or '—'
        if c==2:
            n=self.raw(r,c)
            return '—' if n<0 else (f'{n/1048576:,.2f} MB' if n>=1048576 else f'{n/1024:,.1f} KB' if n>=1024 else f'{n} B')
        if c==4:
            t=self.raw(r,c)
            try:return datetime.fromtimestamp(t).strftime('%Y/%m/%d %H:%M') if t>=0 else '—'
            except (OSError,ValueError,OverflowError):return '—'
        if m is None:return '待讀取'
        if c==3:return self.raw(r,c) or '未知'
        w,h=m.get('width'),m.get('height');return f'{w} × {h}' if w and h else '未知'
    def put_metadata(self,values):
        for p,m in values.items():
            if p not in self.rows:continue
            self.metadata[p]=m;r=self.rows[p]
            self.dataChanged.emit(self.index(r,3),self.index(r,5),[Qt.ItemDataRole.DisplayRole])

class DetailSort(QSortFilterProxyModel):
    def lessThan(self,left,right):
        model=self.sourceModel();i=left.row();j=right.row();col=left.column()
        if col==0:a,b=model.name_keys[i],model.name_keys[j]
        else:a,b=model.raw(i,col),model.raw(j,col)
        return a<b if a!=b else model.path_keys[i]<model.path_keys[j]

def select_rows(view,rows):
    """One selection update, grouped into ranges rather than one signal per row."""
    selection=QItemSelection();model=view.model();root=QModelIndex()
    # Column zero is sufficient: SelectionFlag.Rows expands to the whole row.
    rows=sorted({r for r in rows if 0<=r<model.rowCount(root)})
    if rows:
        start=end=rows[0]
        for r in rows[1:]:
            if r==end+1:end=r;continue
            selection.select(model.index(start,0),model.index(end,0));start=end=r
        selection.select(model.index(start,0),model.index(end,0))
    view.selectionModel().select(selection,QItemSelectionModel.SelectionFlag.ClearAndSelect|QItemSelectionModel.SelectionFlag.Rows)
    if not rows:view.selectionModel().clearSelection()

def create_details(parent):
    table=QTableView(parent);model=DetailModel(table);proxy=DetailSort(table);proxy.setSourceModel(model);proxy.setDynamicSortFilter(False);table.setModel(proxy)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows);table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection);table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers);table.setAlternatingRowColors(True);table.verticalHeader().hide();table.verticalHeader().setDefaultSectionSize(26)
    header=table.horizontalHeader();header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive);header.setStretchLastSection(True);header.setSectionsMovable(True)
    for c,width in enumerate((240,75,95,155,155,110)):table.setColumnWidth(c,width)
    header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    def columns(pos):
        menu=QMenu(header)
        for c,label in enumerate(HEADERS):
            action=menu.addAction(label);action.setCheckable(True);action.setChecked(not table.isColumnHidden(c));action.setEnabled(c!=0)
            action.toggled.connect(lambda on,c=c:table.setColumnHidden(c,not on))
        try:menu.exec(header.viewport().mapToGlobal(pos))
        finally:menu.deleteLater()
    header.customContextMenuRequested.connect(columns)
    table.setSortingEnabled(True);table.sortByColumn(0,Qt.SortOrder.AscendingOrder);return table,model,proxy
