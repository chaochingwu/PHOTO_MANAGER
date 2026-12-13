import hashlib,json,uuid
from pathlib import Path
from folder_actions import checked_folder,_folder_identity
from folder_recycle import plan_folder_recycle
from folder_move_dev13 import _guard_tree,_read_intent
from common_folders import ensure_table
from takeout import reject_links

def ensure_archive(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS folder_catalog_archive (token TEXT PRIMARY KEY,source TEXT NOT NULL,state TEXT NOT NULL,payload TEXT NOT NULL)')

def check_cancel(cancel):
    if cancel is not None and cancel.is_set():raise ValueError('已取消')

def fingerprint(p,cancel=None):
    p=reject_links(p)
    if not p.is_file():raise ValueError('索引來源不存在：'+str(p))
    def ident():
        st=p.stat()
        return [str(st.st_dev),str(st.st_ino),str(st.st_size),str(st.st_mtime_ns)]
    before=ident();h=hashlib.sha256()
    with p.open('rb') as stream:
        while True:
            check_cancel(cancel)
            data=stream.read(1048576)
            if not data:break
            h.update(data)
    if ident()!=before:raise ValueError('檔案在驗證期間變更：'+str(p))
    return [before,h.hexdigest()]

def under(root,p):
    p=Path(p)
    return p==root or root in p.parents

def prepare_archive(plan,db,*,protected=(),cancel=None):
    # This core is not wired to UI until native recycle and restart
    # reconciliation have passed their independent gates.
    check_cancel(cancel)
    if plan_folder_recycle(plan.source,protected=protected)!=plan:
        raise ValueError('來源身分已變更')
    _guard_tree(plan.source,cancel)
    if _read_intent(db) is not None:raise ValueError('未結案的資料夾移動')
    token=uuid.uuid4().hex
    with db.transaction() as conn:
        ensure_table(conn);ensure_archive(conn)
        conn.execute('UPDATE common_folders SET path=path WHERE 0')
        for row in conn.execute("SELECT source FROM folder_catalog_archive WHERE state='PREPARED'"):
            p=Path(row['source'])
            if under(p,plan.source) or under(plan.source,p):
                raise ValueError('已有未結案封存')
        records=[]
        for row in conn.execute('SELECT photo_id,file_path,sha256,favorite,rating,updated_at FROM photos'):
            check_cancel(cancel)
            if not under(plan.source,row['file_path']):continue
            record=dict(row);p=Path(record['file_path'])
            record['fingerprint']=fingerprint(p,cancel)
            record['tag_ids']=[r['tag_id'] for r in conn.execute('SELECT tag_id FROM photo_tags WHERE photo_id=? ORDER BY tag_id',(record['photo_id'],))]
            records.append(record)
        bookmarks=[dict(row) for row in conn.execute('SELECT path,device,inode FROM common_folders') if under(plan.source,row['path'])]
        for row in bookmarks:
            p=checked_folder(row['path'],protected=protected)
            if list(map(str,_folder_identity(p)))!=[row['device'],row['inode']]:
                raise ValueError('捷徑身分已變更')
        check_cancel(cancel)
        if plan_folder_recycle(plan.source,protected=protected)!=plan:raise ValueError('來源身分已變更')
        payload=dict(root_identity=list(map(str,plan.source_id)),parent_identity=list(map(str,plan.parent_id)),photos=records,bookmarks=bookmarks)
        # Durable copy and detachment of active index are atomic.
        # No file bytes are deleted or moved by this module.
        conn.execute('INSERT INTO folder_catalog_archive VALUES(?,?,?,?)',(token,str(plan.source),'PREPARED',json.dumps(payload,ensure_ascii=False)))
        conn.executemany('DELETE FROM photos WHERE photo_id=?',[(r['photo_id'],) for r in records])
        conn.executemany('DELETE FROM common_folders WHERE path=?',[(r['path'],) for r in bookmarks])
    return token

def archive_record(db,token):
    ensure_archive(db.conn)
    row=db.conn.execute('SELECT * FROM folder_catalog_archive WHERE token=?',(token,)).fetchone()
    if row is None:raise ValueError('封存不存在')
    return dict(row)

def restore_archive(db,token,*,protected=(),cancel=None):
    # Explicit restore, never by path alone. A Windows shell restore
    # which changes identity will be rejected, not guessed.
    with db.transaction() as conn:
        ensure_archive(conn);ensure_table(conn)
        conn.execute('UPDATE folder_catalog_archive SET state=state WHERE token=?',(token,))
        row=conn.execute('SELECT * FROM folder_catalog_archive WHERE token=?',(token,)).fetchone()
        if row is None or row['state'] not in ('PREPARED','RECYCLED','MISSING_UNCONFIRMED'):
            raise ValueError('封存不存在或已還原')
        data=json.loads(row['payload'])
        root=checked_folder(row['source'],protected=protected)
        if list(map(str,_folder_identity(root)))!=data['root_identity'] or list(map(str,_folder_identity(root.parent)))!=data['parent_identity']:
            raise ValueError('資料夾身分不符，保留封存')
        _guard_tree(root,cancel)
        for rec in data['photos']:
            check_cancel(cancel)
            if not under(root,rec['file_path']) or fingerprint(Path(rec['file_path']),cancel)!=rec['fingerprint']:
                raise ValueError('照片內容或身分不符，保留封存')
            if conn.execute('SELECT 1 FROM photos WHERE photo_id=? OR file_path=?',(rec['photo_id'],rec['file_path'])).fetchone():
                raise ValueError('索引衝突，保留封存')
        for rec in data['bookmarks']:
            check_cancel(cancel)
            p=checked_folder(rec['path'],protected=protected)
            if not under(root,p) or list(map(str,_folder_identity(p)))!=[rec['device'],rec['inode']]:
                raise ValueError('捷徑身分不符')
            if conn.execute('SELECT 1 FROM common_folders WHERE path=?',(rec['path'],)).fetchone():raise ValueError('捷徑衝突')
        check_cancel(cancel)
        for rec in data['photos']:
            conn.execute('INSERT INTO photos(photo_id,file_path,sha256,favorite,rating,updated_at) VALUES(?,?,?,?,?,?)',tuple(rec[k] for k in ('photo_id','file_path','sha256','favorite','rating','updated_at')))
            conn.executemany('INSERT INTO photo_tags(photo_id,tag_id) VALUES(?,?)',[(rec['photo_id'],t) for t in rec['tag_ids']])
        conn.executemany('INSERT INTO common_folders(path,device,inode) VALUES(?,?,?)',[(r['path'],r['device'],r['inode']) for r in data['bookmarks']])
        # Preserve history, including payload, after restore.
        conn.execute("UPDATE folder_catalog_archive SET state='RESTORED' WHERE token=?",(token,))
    return root
