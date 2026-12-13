import os
from pathlib import Path
from dataclasses import dataclass
from folder_actions import checked_folder,_folder_identity
from folder_move_dev13 import _guard_tree,_read_intent
from common_folders import ensure_table
from recycle_backend import recycle_only

@dataclass(frozen=True)
class FolderRecyclePlan:
    source: Path
    source_id: tuple
    parent_id: tuple

def plan_folder_recycle(source,*,protected=()):
    src=checked_folder(source,protected=protected)
    if src==src.parent or any(src in Path(x).resolve().parents for x in protected):
        raise ValueError('不可回收磁碟根目錄或包含受保護資料的資料夾')
    return FolderRecyclePlan(src,_folder_identity(src),_folder_identity(src.parent))

def execute_folder_recycle(plan,db,*,protected=(),cancel=None,trash=None):
    if os.name!='nt' and trash is None:raise OSError('僅支援 Windows 資源回收筒')
    trash=recycle_only if trash is None else trash
    def check():
        if cancel is not None and cancel.is_set():raise ValueError('已取消')
        if plan_folder_recycle(plan.source,protected=protected)!=plan:
            raise ValueError('來源資料夾已變更，未回收')
    check()
    _guard_tree(plan.source,cancel)
    if _read_intent(db) is not None:raise ValueError('請先完成未結案的資料夾復原')
    # Hold the catalog writer lock from the final catalog check until
    # the single native recycle operation completes. Never erase rows.
    ensure_table(db.conn)
    with db.transaction() as conn:
        conn.execute('UPDATE common_folders SET path=path WHERE 0')
        for table,column in (('photos','file_path'),('common_folders','path')):
            for row in conn.execute(f'SELECT {column} FROM {table}'):
                p=Path(row[column])
                if plan.source==p or plan.source in p.parents:
                    raise ValueError('含照片索引或常用捷徑；尚未支援可復原的索引封存，未回收')
                if cancel is not None and cancel.is_set():raise ValueError('已取消')
        check()
        trash(str(plan.source))
        # lstat distinguishes an absent path from inaccessible media.
        try:plan.source.lstat()
        except FileNotFoundError:pass
        else:raise OSError('來源仍存在，不能確認回收成功')
    return plan.source
