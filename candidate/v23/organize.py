"""Recoverable batch organizing. Never permanently delete an original.

Same-volume moves can use a journaled no-clobber native move. Other moves
retain verified originals in a private recovery directory. No automatic purge.
"""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import json, os, shutil, uuid
from safe_file_engine import SafetyError, compute_sha256
from takeout import reject_links, safe_relative, media_groups, reserve_media_targets
from import_export import read_exif_date

RECOVERY = '.PHOTO_MANAGER_RECOVERY'

@dataclass(frozen=True)
class MoveAction:
    source: Path
    dest: Path
    sha256: str
    size: int
    identity: tuple | None = None


def in_recovery(p):
    return any(x.casefold() == RECOVERY.casefold() for x in Path(p).parts)


def checked_file(p, digest, *, cancel=None):
    p=reject_links(p)
    if not p.is_file() or compute_sha256(p,cancel=cancel)!=digest:
        raise SafetyError(f'檔案已變更或不存在：{p}')
    return p


def file_identity(path):
    path=reject_links(path)
    if not path.is_file(): raise SafetyError(f'來源不存在：{path}')
    st=path.stat()
    return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)


def nearest_parent(path):
    p=reject_links(path.parent)
    while not p.exists(): p=p.parent
    if not p.is_dir(): raise SafetyError(f'目的資料夾無效：{p}')
    return p


def check_identity(path, expected):
    if file_identity(path)!=tuple(expected): raise SafetyError(f'檔案已變更：{path}')


def native_move(source,dest,identity):
    # Windows rename is atomic and fails on an existing destination.
    # POSIX test environments use no-clobber link/unlink, never data copying.
    source=reject_links(source); dest=reject_links(dest)
    check_identity(source,identity)
    parent=nearest_parent(dest)
    if parent.stat().st_dev!=identity[0]: raise SafetyError('目的磁碟已變更')
    dest.parent.mkdir(parents=True,exist_ok=True)
    reject_links(dest)
    if dest.parent.stat().st_dev!=identity[0] or dest.exists() or dest.is_symlink():
        raise SafetyError('目的已存在或磁碟變更')
    check_identity(source,identity)
    if os.name=='nt': os.rename(source,dest)
    else:
        os.link(source,dest,follow_symlinks=False)
        check_identity(dest,identity); check_identity(source,identity)
        source.unlink()
    check_identity(dest,identity)


def select_organize_formats(paths, extensions):
    """Respect selected extensions; do not split a recognized selected Live Photo pair."""
    extensions={ext.casefold() for ext in extensions}
    result=[]
    for group in media_groups(dict.fromkeys(paths)):
        chosen=[p for p in group if p.suffix.casefold() in extensions]
        if len(group)>1 and chosen and len(chosen)!=len(group):
            raise SafetyError('Live Photo 配對不可分開整理，請同時勾選照片及 MOV 格式')
        result.extend(chosen)
    return result


def preview_organize(sources, root, namer, *, in_place=False, number_conflicts=False, native=False, cancel=None, progress=None):
    root=reject_links(root)
    if not root.is_dir() or in_recovery(root): raise SafetyError('目的資料夾無效')
    def check():
        if cancel is not None and cancel.is_set(): raise SafetyError('整理規劃已取消')
    srcs=[]; seen=set(); reserved=set(); actions=[]
    for raw in sources:
        check(); p=reject_links(raw)
        if p in seen: continue
        seen.add(p); srcs.append(p)
        if not p.is_file() or in_recovery(p): raise SafetyError(f'來源無效：{p}')
        if in_place and not p.is_relative_to(root): raise SafetyError('來源不在整理根目錄內')
        if not in_place and p.is_relative_to(root): raise SafetyError('來源位於目的目錄內')
    processed=0
    for i,group in enumerate(media_groups(srcs)):
        check()
        if progress: progress(processed,len(srcs),group[0])
        check()
        first=group[0]; raw=namer(first,i,read_exif_date(first)); rel=safe_relative(raw if Path(raw).suffix else str(raw)+first.suffix)
        def candidates(stem):
            check()
            pending = []
            for p in group:
                target=reject_links(root/rel.parent/(stem+(rel.suffix if p==first else p.suffix)))
                if not target.is_relative_to(root) or in_recovery(target): raise SafetyError('目的越界')
                if target.suffix.casefold()!=p.suffix.casefold(): raise SafetyError('不可改變副檔名')
                if str(target).casefold()==str(p).casefold():
                    if str(target)!=str(p): raise SafetyError('暫不支援僅大小寫改名')
                    continue
                pending.append((p,target))
            return pending
        for p,target in reserve_media_targets(rel.stem,candidates,reserved,number_conflicts=number_conflicts):
            check(); identity=file_identity(p)
            direct=native and bool(identity[1]) and nearest_parent(target).stat().st_dev==identity[0]
            actions.append(MoveAction(p,target,'' if direct else compute_sha256(p,cancel=cancel),identity[2],identity if direct else None))
        processed+=len(group)
    if progress: progress(processed,len(srcs),None)
    check()
    if sum(a.size for a in actions if a.identity is None)>shutil.disk_usage(root).free: raise SafetyError('目的磁碟容量不足')
    return tuple(actions)


def duplicate_groups(paths, *, cancel=None, progress=None):
    """Disk-backed candidate index; only duplicate groups enter the result."""
    import sqlite3
    import tempfile
    def check():
        if cancel is not None and cancel.is_set():raise SafetyError('去重規劃已取消')
    with tempfile.TemporaryDirectory(prefix='prismora-dedup-') as tmp:
        db=sqlite3.connect(str(Path(tmp)/'index.sqlite'))
        try:
            db.execute('PRAGMA cache_size=-8192')
            db.execute('PRAGMA temp_store=FILE')
            db.execute('PRAGMA temp.cache_size=-4096')
            if cancel is not None:
                db.set_progress_handler(lambda: int(cancel.is_set()), 1000)
            db.execute('CREATE TABLE files (path TEXT PRIMARY KEY, size INTEGER NOT NULL, digest TEXT)')
            for raw in paths:
                check(); p=reject_links(raw)
                if in_recovery(p) or not p.is_file():continue
                db.execute('INSERT OR IGNORE INTO files(path,size) VALUES (?,?)',(str(p),p.stat().st_size))
            db.commit()
            db.execute('CREATE INDEX size_idx ON files(size)')
            db.execute('CREATE TEMP TABLE candidates AS SELECT path FROM files WHERE size IN (SELECT size FROM files GROUP BY size HAVING COUNT(*)>1)')
            total=db.execute('SELECT COUNT(*) FROM candidates').fetchone()[0]
            for i,(name,) in enumerate(db.execute('SELECT path FROM candidates')):
                check(); p=Path(name)
                if progress:progress(i,total,p)
                digest=compute_sha256(p,cancel=cancel)
                db.execute('UPDATE files SET digest=? WHERE path=?',(digest,name))
            db.commit()
            check()
            db.execute('CREATE INDEX digest_idx ON files(digest)')
            result=[]
            for (digest,) in db.execute('SELECT digest FROM files WHERE digest IS NOT NULL GROUP BY digest HAVING COUNT(*)>1'):
                check()
                group=[]
                for (name,) in db.execute('SELECT path FROM files WHERE digest=? ORDER BY rowid',(digest,)):
                    check(); group.append(Path(name))
                result.append(tuple(group))
            check()
            if progress:progress(total,total,None)
            return result
        except sqlite3.OperationalError:
            check()
            raise
        finally:
            db.close()


class RecoverableOrganizer:
    def __init__(self, engine):
        self.engine=engine; self.logs=engine.state_dir/'organize_history'; self.logs.mkdir(exist_ok=True)
    def _append(self,path,record):
        with path.open('a',encoding='utf-8') as f:
            f.write(json.dumps(record,ensure_ascii=False,default=str)+'\n'); f.flush(); os.fsync(f.fileno())
    def _recovery_path(self,source,opid):
        folder=reject_links(source.parent/RECOVERY/opid)
        folder.mkdir(mode=0o700,parents=True,exist_ok=False)
        return folder/source.name
    def execute(self,plan, *, cancel=None, progress=None, preflight_progress=None):
        plan=tuple(plan); reserved=set()
        for i,a in enumerate(plan):
            if preflight_progress: preflight_progress(i,len(plan),a.source)
            if cancel is not None and cancel.is_set(): return None, []
            if in_recovery(a.source) or in_recovery(a.dest): raise SafetyError("禁止操作復原區")
            if a.identity is not None: check_identity(a.source,a.identity)
            else: checked_file(a.source,a.sha256,cancel=cancel)
            reject_links(a.dest)
            key=str(a.dest).casefold()
            if a.dest.exists() or a.dest.is_symlink() or key in reserved: raise SafetyError('目的已存在，請重新預覽')
            reserved.add(key)
        if preflight_progress: preflight_progress(len(plan),len(plan),None)
        if cancel is not None and cancel.is_set(): return None, []
        opid=uuid.uuid4().hex; log=self.logs/(opid+'.jsonl'); completed=[]
        self._append(log,{'event':'START','id':opid,'count':len(plan)})
        # Preview places paired media consecutively; cancel only before the next pair/file.
        continuations = {g[1] for g in media_groups(a.source for a in plan) if len(g)==2}
        for i,a in enumerate(plan):
            if cancel is not None and cancel.is_set() and a.source not in continuations:
                self._append(log,{'event':'STOPPED','count':len(completed)})
                return log,completed
            if progress is not None: progress(i,len(plan),a.source)
            if cancel is not None and cancel.is_set() and a.source not in continuations:
                self._append(log,{'event':'STOPPED','count':len(completed)})
                return log,completed
            if a.identity is not None:
                record={'source':str(a.source),'dest':str(a.dest),'identity':a.identity,'mode':'native'}
                self._append(log,dict(record,event='PREPARED'))
                native_move(a.source,a.dest,a.identity)
                self._append(log,dict(record,event='MOVED',dest_identity=file_identity(a.dest))); completed.append(record)
                if progress is not None: progress(i+1,len(plan),a.source)
                continue
            # Verified new copy before changing the original name.
            self.engine.safe_copy_or_overwrite(a.source,a.dest,allow_overwrite=False,expected_source_sha256=a.sha256)
            checked_file(a.source,a.sha256); checked_file(a.dest,a.sha256)
            recovery=self._recovery_path(a.source,uuid.uuid4().hex)
            record={'source':str(a.source),'dest':str(a.dest),'recovery':str(recovery),'sha256':a.sha256}
            self._append(log,dict(record,event='PREPARED'))
            checked_file(a.source,a.sha256); checked_file(a.dest,a.sha256)
            if recovery.exists(): raise SafetyError('復原位置已存在')
            # Private, newly-created directory; atomic rename on same volume.
            # No unlink of any original, even in the event of a race.
            os.rename(a.source,recovery)
            checked_file(recovery,a.sha256); checked_file(a.dest,a.sha256)
            self._append(log,dict(record,event='MOVED',dest_identity=file_identity(a.dest),recovery_identity=file_identity(recovery))); completed.append(record)
            if progress is not None: progress(i+1,len(plan),a.source)
        self._append(log,{'event':'END','count':len(completed)})
        return log,completed
    def recent(self):
        return sorted(self.logs.glob('*.jsonl'),key=lambda p:p.stat().st_mtime_ns,reverse=True)
    def undo(self,log):
        log=reject_links(log)
        if log.parent!=self.logs.absolute(): raise SafetyError('非本程式操作紀錄')
        records=[json.loads(x) for x in log.read_text(encoding='utf-8').splitlines() if x]
        # A damaged/truncated journal fails closed; never infer missing paths.
        # PREPARED records also recover operations interrupted after rename.
        done={r['source'] for r in records if r.get('event')=='UNDONE'}; results=[]
        undo_started={r['source'] for r in records if r.get('event')=='UNDO_PREPARED'}
        restored={r['source']:r for r in records if r.get('event')=='UNDO_RESTORED'}
        park_intents={r['source']:r for r in records if r.get('event')=='UNDO_PARK'}
        for r in reversed([r for r in records if r.get('event')=='PREPARED']):
            if r['source'] in done: continue
            if r.get('mode')=='native':
                src,dst=map(Path,(r['source'],r['dest'])); identity=r['identity']
                if in_recovery(src) or in_recovery(dst): raise SafetyError('復原紀錄路徑不正確')
                reject_links(src); reject_links(dst)
                if src.exists() and not dst.exists():
                    check_identity(src,identity)
                    if r['source'] in undo_started:
                        self._append(log,dict(r,event='UNDONE')); results.append(r)
                    continue
                if src.exists() or not dst.exists(): raise SafetyError('原位置已有檔案或目的檔不存在，保留所有資料')
                check_identity(dst,identity)
                self._append(log,dict(r,event='UNDO_PREPARED'))
                native_move(dst,src,identity)
                self._append(log,dict(r,event='UNDONE')); results.append(r)
                continue
            src,dst,rec=map(Path,(r['source'],r['dest'],r['recovery'])); digest=r['sha256']
            if not in_recovery(rec) or in_recovery(src) or in_recovery(dst): raise SafetyError("復原紀錄路徑不正確")
            reject_links(src); reject_links(dst); reject_links(rec)
            state=restored.get(r['source'])
            park=park_intents.get(r['source'])
            if not rec.exists():
                if state or park:raise SafetyError('復原原檔不存在，保留現有資料')
                continue
            checked_file(rec,digest)
            if state is None:
                # Only a durably recorded identity authorizes continuation.
                # Never adopt an existing file solely because its hash matches.
                if park or src.exists() or src.is_symlink():
                    raise SafetyError(f'原位置已有檔案或舊復原紀錄未確認，保留所有資料：{src}')
                checked_file(dst,digest)
                dst_identity=file_identity(dst)
                self._append(log,dict(r,event='UNDO_PREPARED'))
                self.engine.safe_copy_or_overwrite(rec,src,allow_overwrite=False,expected_source_sha256=digest)
                checked_file(src,digest); checked_file(dst,digest)
                check_identity(dst,dst_identity)
                state=dict(r,event='UNDO_RESTORED',restored_identity=file_identity(src),dest_identity=dst_identity)
                self._append(log,state)
            if any(state.get(k)!=r[k] for k in ('source','dest','recovery','sha256')):
                raise SafetyError('復原紀錄不一致，保留資料')
            checked_file(src,digest); check_identity(src,state['restored_identity'])
            dst_identity=state['dest_identity']
            if park is None:
                checked_file(dst,digest); check_identity(dst,dst_identity)
                parked=self._recovery_path(dst,uuid.uuid4().hex)
                park=dict(r,event='UNDO_PARK',parked=str(parked))
                self._append(log,park)
            else:
                if any(park.get(k)!=r[k] for k in ('source','dest','recovery','sha256')):
                    raise SafetyError('停放紀錄不一致，保留資料')
                parked=reject_links(Path(park['parked']))
                if parked.name!=dst.name or parked.parent.parent!=dst.parent/RECOVERY:
                    raise SafetyError('停放路徑不正確，保留資料')
            if parked.exists():
                if dst.exists() or dst.is_symlink():raise SafetyError('停放及目的檔同時存在，保留資料')
                checked_file(parked,digest);check_identity(parked,dst_identity)
            else:
                checked_file(dst,digest);check_identity(dst,dst_identity)
                checked_file(src,digest);check_identity(src,state['restored_identity'])
                # No-clobber same-volume move into the recorded private path.
                native_move(dst,parked,dst_identity)
                checked_file(parked,digest)
            self._append(log,dict(r,event='UNDONE',parked=str(parked))); results.append(r)
        return results
