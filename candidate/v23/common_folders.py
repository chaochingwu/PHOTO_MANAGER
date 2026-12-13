from pathlib import Path
from folder_actions import checked_folder, _folder_identity

def ensure_table(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS common_folders (path TEXT PRIMARY KEY, device TEXT NOT NULL, inode TEXT NOT NULL)')

def identity(p):
    return tuple(map(str,_folder_identity(p)))

def add_folder(db,path,*,protected=()):
    p=checked_folder(path,protected=protected)
    if any(p in Path(raw).resolve().parents for raw in protected):
        raise ValueError('不可加入含內部資料的資料夾')
    device,inode=identity(p)
    with db.transaction() as conn:
        ensure_table(conn)
        conn.execute('INSERT INTO common_folders(path,device,inode) VALUES(?,?,?) ON CONFLICT(path) DO UPDATE SET device=excluded.device,inode=excluded.inode',(str(p),device,inode))
    return p

def list_folders(db):
    ensure_table(db.conn)
    return [row['path'] for row in db.conn.execute('SELECT path FROM common_folders ORDER BY path COLLATE NOCASE')]

def remove_folder(db,path):
    with db.transaction() as conn:
        ensure_table(conn)
        return conn.execute('DELETE FROM common_folders WHERE path=?',(str(path),)).rowcount==1

def open_folder(db,path,*,protected=()):
    ensure_table(db.conn)
    row=db.conn.execute('SELECT device,inode FROM common_folders WHERE path=?',(str(path),)).fetchone()
    if row is None:raise ValueError('此常用資料夾已移除')
    p=checked_folder(path,protected=protected)
    if identity(p)!=(row['device'],row['inode']):
        raise ValueError('資料夾已變更或磁碟已替換；請重新加入')
    return p

def plan_remap(conn,source,target):
    ensure_table(conn)
    changes=[]
    for row in conn.execute('SELECT path FROM common_folders'):
        p=Path(row['path'])
        if p==target or target in p.parents:
            raise ValueError('目的端存在常用資料夾紀錄，請先確認')
        if p==source or source in p.parents:
            changes.append((str(target/p.relative_to(source)),row['path']))
    return changes

def apply_remap(conn,changes):
    conn.executemany('UPDATE common_folders SET path=? WHERE path=?',changes)
