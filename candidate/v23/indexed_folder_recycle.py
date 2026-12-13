from pathlib import Path
from folder_actions import checked_folder,_folder_identity
from folder_catalog_archive import ensure_archive,prepare_archive,archive_record,restore_archive
from folder_recycle import execute_folder_recycle
import json

def list_archives(db,*,pending_only=False):
    ensure_archive(db.conn)
    states=('PREPARED',) if pending_only else ('PREPARED','RECYCLED','MISSING_UNCONFIRMED')
    placeholders=','.join('?' for _ in states)
    return [dict(r) for r in db.conn.execute('SELECT token,source,state FROM folder_catalog_archive WHERE state IN ('+placeholders+') ORDER BY rowid DESC',states)]

def set_state(db,token,state):
    with db.transaction() as conn:
        if conn.execute("UPDATE folder_catalog_archive SET state=? WHERE token=? AND state='PREPARED'",(state,token)).rowcount!=1:
            raise ValueError('封存狀態已變更')

def reconcile_archive(db,token,*,protected=()):
    row=archive_record(db,token)
    if row['state']!='PREPARED':raise ValueError('不是未結案封存')
    root=Path(row['source']);data=json.loads(row['payload'])
    parent=checked_folder(root.parent,protected=protected)
    if list(map(str,_folder_identity(parent)))!=data['parent_identity']:
        raise ValueError('來源父資料夾失聯或身分變更，保留封存')
    try:root.lstat()
    except FileNotFoundError:
        # Absence does not prove Windows recycled it. Never retry a
        # destructive operation or attach metadata to a replacement.
        set_state(db,token,'MISSING_UNCONFIRMED')
        return 'MISSING_UNCONFIRMED'
    restore_archive(db,token,protected=protected)
    return 'RESTORED'

def recycle_indexed_folder(plan,db,*,protected=(),cancel=None,trash=None):
    if list_archives(db,pending_only=True):raise ValueError('請先核對未結案封存')
    token=prepare_archive(plan,db,protected=protected,cancel=cancel)
    try:
        execute_folder_recycle(plan,db,protected=protected,cancel=cancel,trash=trash)
    except Exception:
        # If the original survives intact, restore active index. If
        # it disappeared or was replaced, keep metadata detached.
        try:reconcile_archive(db,token,protected=protected)
        except Exception as exc:
            raise RuntimeError('索引已安全封存；需重新啟動並核對原始資料夾') from exc
        raise
    set_state(db,token,'RECYCLED')
    return plan.source,token
