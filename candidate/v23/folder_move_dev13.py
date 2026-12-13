import os
from pathlib import Path
from dataclasses import dataclass
from folder_actions import checked_folder, validate_folder_name, _folder_identity
from organize import in_recovery
from takeout import reject_links

@dataclass(frozen=True)
class FolderMovePlan:
    source: Path
    parent: Path
    target: Path
    source_id: tuple
    source_parent_id: tuple
    parent_id: tuple

def plan_folder_move(source, parent, name=None, *, protected=()):
    src=checked_folder(source,protected=protected)
    dst=checked_folder(parent,protected=protected)
    if src==src.parent or src==dst or src in dst.parents:
        raise ValueError('Root or recursive folder move prohibited')
    if any(src in Path(raw).resolve().parents for raw in protected):
        raise ValueError('Source contains protected data')
    name=src.name if name is None else name
    validate_folder_name(name)
    target=reject_links(dst/name)
    if in_recovery(target):raise ValueError('Recovery directory prohibited')
    for raw in protected:
        root=Path(raw).resolve()
        if target==root or root in target.parents or target in root.parents:
            raise ValueError('Protected target')
    if any(x.name.casefold()==name.casefold() for x in dst.iterdir()):
        raise FileExistsError(str(target))
    sid=_folder_identity(src)
    pid=_folder_identity(dst)
    if sid[0]!=pid[0]:raise ValueError('Cross-volume folder move not enabled')
    return FolderMovePlan(src,dst,target,sid,_folder_identity(src.parent),pid)

def _guard_tree(root, cancel):
    # Native move preserves file bytes and structure. Reject links
    # and recovery subtrees rather than moving their hidden state.
    pending=[root]
    while pending:
        if cancel is not None and cancel.is_set():raise ValueError('Cancelled')
        with os.scandir(pending.pop()) as entries:
            for item in entries:
                if cancel is not None and cancel.is_set():raise ValueError('Cancelled')
                p=Path(item.path)
                reject_links(p)
                if in_recovery(p):raise ValueError('Source contains recovery data')
                if item.is_dir(follow_symlinks=False):pending.append(p)

def _journal_table(db):
    db.conn.execute('CREATE TABLE IF NOT EXISTS folder_move_intent (singleton INTEGER PRIMARY KEY CHECK(singleton=1), token TEXT NOT NULL, payload TEXT NOT NULL)')

def _journal_payload(plan):
    import json
    return json.dumps(dict(source=str(plan.source),parent=str(plan.parent),
        target=str(plan.target),source_id=plan.source_id,
        source_parent_id=plan.source_parent_id,parent_id=plan.parent_id))

def _record_intent(plan,db):
    import uuid
    _journal_table(db)
    token=uuid.uuid4().hex
    with db.transaction() as conn:
        conn.execute('INSERT INTO folder_move_intent VALUES (1,?,?)',(token,_journal_payload(plan)))
    return token

def _read_intent(db):
    _journal_table(db)
    return db.conn.execute('SELECT token,payload FROM folder_move_intent WHERE singleton=1').fetchone()

def _lock_intent(conn,token):
    # Acquire SQLite write lock before any filesystem change.
    if conn.execute('UPDATE folder_move_intent SET token=token WHERE token=?',(token,)).rowcount!=1:
        raise RuntimeError('Folder move intent no longer active')

def _identity_if_present(p):
    try:p.lstat()
    except FileNotFoundError:return None
    p=reject_links(p)
    if not p.is_dir():raise ValueError('Recovery path is not a directory')
    return _folder_identity(p)

def recover_folder_move(db, *, protected=(), move=None, expected_token=None):
    # Explicit recovery only. Never guess if either directory was replaced.
    # A committed catalog move deletes its intent in the same transaction.
    import json
    if move is None:
        if os.name!='nt':raise RuntimeError('Native recovery requires Windows')
        move=os.rename
    row=_read_intent(db)
    if row is None:return False
    token=row['token']
    if expected_token is not None and expected_token!=token:
        raise RuntimeError('Different folder move intent')
    raw=json.loads(row['payload'])
    src,parent,target=map(Path,(raw['source'],raw['parent'],raw['target']))
    identity=tuple(raw['source_id'])
    with db.transaction() as conn:
        _lock_intent(conn,token)
        if (target.parent!=parent or src==src.parent or src==target or
            src in target.parents or target in src.parents):
            raise ValueError('Invalid recovery paths')
        validate_folder_name(target.name)
        for p in (src,target):
            if in_recovery(p):raise ValueError('Protected recovery path')
            for item in protected:
                root=Path(item).resolve()
                if p==root or p in root.parents or root in p.parents:
                    raise ValueError('Protected recovery path')
        if (checked_folder(src.parent,protected=protected)!=src.parent or
            checked_folder(parent,protected=protected)!=parent or
            _folder_identity(src.parent)!=tuple(raw['source_parent_id']) or
            _folder_identity(parent)!=tuple(raw['parent_id'])):
            raise ValueError('Recovery parent identity changed')
        a,b=_identity_if_present(src),_identity_if_present(target)
        if a==identity and b is None:
            pass
        elif a is None and b==identity:
            # No overwrite, no content copy. If this process dies after
            # the reverse move, the next recovery sees original intact.
            move(target,src)
            if _identity_if_present(src)!=identity or _identity_if_present(target) is not None:
                raise ValueError('Recovery result ambiguous')
        else:
            raise ValueError('Recovery paths ambiguous; retain intent')
        conn.execute('DELETE FROM folder_move_intent WHERE token=?',(token,))
    return True

def execute_folder_move(plan, db, *, protected=(), cancel=None, move=None):
    if move is None:
        if os.name!='nt':raise RuntimeError('Native folder move requires Windows')
        move=os.rename
    def check():
        if cancel is not None and cancel.is_set():raise ValueError('Cancelled')
        current=plan_folder_move(plan.source,plan.parent,plan.target.name,protected=protected)
        if current!=plan:raise ValueError('Folder identity changed')
    check()
    _guard_tree(plan.source,cancel)
    # Durable intent precedes filesystem changes; another unfinished
    # move blocks this operation until explicit recovery succeeds.
    token=_record_intent(plan,db)
    try:
        with db.transaction() as conn:
            _lock_intent(conn,token)
            changes=[]
            from common_folders import plan_remap,apply_remap
            bookmarks=plan_remap(conn,plan.source,plan.target)
            for row in conn.execute('SELECT photo_id,file_path FROM photos'):
                if cancel is not None and cancel.is_set():raise ValueError('Cancelled')
                p=Path(row['file_path'])
                if p==plan.target or plan.target in p.parents:
                    raise ValueError('Destination catalog entries already exist')
                if plan.source in p.parents:
                    changes.append((str(plan.target/p.relative_to(plan.source)),row['photo_id']))
            check()
            move(plan.source,plan.target)
            if _identity_if_present(plan.target)!=plan.source_id:
                raise ValueError('Moved directory identity changed')
            conn.executemany('UPDATE photos SET file_path=? WHERE photo_id=?',changes)
            apply_remap(conn,bookmarks)
            conn.execute('DELETE FROM folder_move_intent WHERE token=?',(token,))
    except Exception:
        # The SQLite context has rolled back. If an ambiguous state
        # prevents recovery, keep the intent and both paths intact.
        try:
            recover_folder_move(db,protected=protected,move=move,expected_token=token)
        except Exception as rollback:
            raise RuntimeError('Folder move recovery required; inspect both paths and catalog') from rollback
        raise
    return plan.target
