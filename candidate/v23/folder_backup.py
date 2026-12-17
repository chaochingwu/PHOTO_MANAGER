"""Independent, one-way, non-destructive backup. No photo catalog dependency."""
from __future__ import annotations
import hashlib
import logging
import os
from pathlib import Path
import shutil
import stat
import tempfile
import time
from dataclasses import dataclass, field


class BackupStopped(Exception):
    pass


@dataclass
class BackupResult:
    total: int = 0
    copied: int = 0
    identical: int = 0
    versioned: int = 0
    directories: int = 0
    errors: list = field(default_factory=list)
    stopped: str = ''
    scan_seconds: float = 0.0
    transfer_seconds: float = 0.0
    elapsed_seconds: float = 0.0
    copied_bytes: int = 0
    compared_bytes: int = 0


def _inspect(path):
    """One non-following metadata read per component, including the leaf.

    No cache survives a call: parent/root/reparse validation remains fresh.
    """
    p = Path(path)
    if not p.is_absolute():
        p = p.absolute()
    if any(x.casefold() == '.photo_manager_recovery' for x in p.parts):
        raise ValueError(f'禁止備份軟體復原區：{p}')
    leaf = None
    current = str(p)
    first = True
    while True:
        try:
            st = os.lstat(current)
        except FileNotFoundError:
            st = None
        if st is not None and (stat.S_ISLNK(st.st_mode) or getattr(st, 'st_file_attributes', 0) & 0x400):
            raise ValueError(f'不支援連結或重解析點：{current}')
        if first:
            leaf = st
            first = False
        parent = os.path.dirname(current)
        if parent == current or not parent:
            break
        current = parent
    return p, leaf


def _checked(path):
    return _inspect(path)[0]


def _identity(p):
    p, s = _inspect(p)
    if s is None:
        raise FileNotFoundError(p)
    return s.st_dev, s.st_ino


def _regular_snapshot(p, s):
    if s is None:
        raise FileNotFoundError(p)
    if not stat.S_ISREG(s.st_mode):
        raise ValueError(f'非一般檔案：{p}')
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def _snapshot(p):
    return _regular_snapshot(*_inspect(p))


def _hash(path, check):
    digest = hashlib.sha256()
    with _checked(path).open('rb') as f:
        while True:
            check()
            chunk = f.read(1024*1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.digest()


def backup(source, destination, *, cancel=None, progress=None, excluded=(), phase_progress=None):
    """Copy new content and retain all existing files. Changed same-name files
    receive a numbered sibling; repeats skip identical bytes. Never delete or
    overwrite either root. Cancellation is checked during every streaming copy.
    progress(done,total,path) is invoked on the worker thread.
    """
    started = time.perf_counter()
    src, dst = (_checked(p).resolve(strict=True) for p in (source, destination))
    if not src.is_dir() or not dst.is_dir():
        raise ValueError('來源與目的資料夾必須存在')
    if src == dst or src in dst.parents or dst in src.parents:
        raise ValueError('來源與目的資料夾不可相同或互相包含')
    for root in (src, dst):
        for item in excluded:
            p = Path(item).resolve()
            if root == p or p in root.parents or root in p.parents:
                raise ValueError('不可包含軟體內部資料')
    roots = {src:_identity(src), dst:_identity(dst)}
    result = BackupResult()

    def check():
        if cancel is not None and cancel.is_set():
            raise BackupStopped('已取消，未完成的檔案不會發布')
        try:
            if any(_identity(p) != identity for p, identity in roots.items()):
                raise OSError('root replaced')
        except (OSError, ValueError) as exc:
            raise BackupStopped('來源或目的資料夾失聯／已變更，安全停止') from exc

    def emit(n, total, path):
        if progress is not None:
            progress(n, total, path)

    def phase(name, n, total, path):
        if phase_progress is not None:
            phase_progress(name, n, total, path)

    def error(p, exc):
        result.errors.append((str(p), str(exc)))
        logging.warning('Backup failed: %s: %s', p, exc)

    def publish(a, b, source_snapshot):
        check()
        _checked(b)
        parent = _identity(b.parent)
        if b.exists():
            raise FileExistsError(b)
        if shutil.disk_usage(b.parent).free < source_snapshot[2]:
            raise OSError('目的磁碟空間不足')
        fd, raw = tempfile.mkstemp(dir=b.parent, prefix='.prismora_backup_')
        tmp = Path(raw)
        tmp_id = _identity(tmp)
        digest = hashlib.sha256()
        try:
            with os.fdopen(fd,'wb') as out, a.open('rb') as inp:
                opened = os.fstat(inp.fileno())
                if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns) != source_snapshot:
                    raise OSError('來源檔案已變更')
                while True:
                    check()
                    block = inp.read(1024*1024)
                    if not block:
                        break
                    out.write(block); digest.update(block)
                out.flush(); os.fsync(out.fileno())
            if _snapshot(a) != source_snapshot:
                raise OSError('複製期間來源已變更')
            if tmp.stat().st_size != source_snapshot[2] or _hash(tmp, check) != digest.digest():
                raise OSError('暫存檔內容驗證失敗')
            shutil.copystat(a,tmp)
            check(); _checked(b)
            if _identity(b.parent) != parent or _identity(tmp) != tmp_id or _snapshot(a) != source_snapshot:
                raise BackupStopped('檔案或資料夾已變更，安全停止')
            if os.name == 'nt':
                os.rename(tmp,b)  # Windows fails if b already exists.
            else:
                os.link(tmp,b)  # Atomic no-clobber; unsupported filesystem fails closed.
                tmp.unlink()
        finally:
            # Never remove a new device's file after a mount has changed.
            try:
                if _identity(tmp.parent) == parent and _identity(tmp) == tmp_id:
                    if os.name == 'nt': os.chmod(tmp,stat.S_IWRITE)
                    tmp.unlink()
            except (OSError, ValueError):
                pass

    scan_started = time.perf_counter()
    transfer_started = None
    try:
        phase("掃描來源", 0, 0, src)
        folders, files = [], []
        def walk_error(exc): raise BackupStopped(f'來源讀取失敗：{exc}')
        for base, dirs, names in os.walk(src, followlinks=False, onerror=walk_error):
            check()
            for name in dirs[:]:
                p=Path(base)/name
                try:
                    _checked(p)
                except ValueError as exc:
                    dirs.remove(name); error(p,exc); continue
                folders.append(p)
            for name in names:
                if cancel is not None and cancel.is_set():
                    raise BackupStopped("已取消掃描，尚未發布新檔案")
                p=Path(base)/name
                try: _snapshot(p)
                except (OSError,ValueError) as exc: error(p,exc); continue
                files.append(p)
                if len(files) % 256 == 0:
                    phase("掃描來源", len(files), 0, p)
        files.sort(key=lambda p: str(p).casefold())
        reserved={p.relative_to(src).as_posix().casefold() for p in (*folders,*files)}
        result.total=len(files)
        result.scan_seconds=time.perf_counter()-scan_started
        transfer_started=time.perf_counter()
        phase("建立目的資料夾", 0, len(folders), dst)
        for folder in folders:
            check(); target=dst/folder.relative_to(src)
            try:
                _checked(target); target.mkdir(parents=True,exist_ok=True); result.directories+=1
            except (OSError,ValueError) as exc: error(folder,exc)
        for i,a in enumerate(files):
            check(); emit(i,result.total,a); phase("比對／備份", i, result.total, a)
            b=dst/a.relative_to(src)
            try:
                snap=_snapshot(a); _checked(b); b.parent.mkdir(parents=True,exist_ok=True)
                digest=None; candidate=b; n=0
                while True:
                    check()
                    _, current = _inspect(candidate)
                    if current is None:
                        publish(a,candidate,snap); result.copied+=1
                        result.copied_bytes+=snap[2]
                        if n: result.versioned+=1
                        break
                    before=_regular_snapshot(candidate,current)
                    if before[2]==snap[2] and before[:2]!=snap[:2]:
                        if digest is None:
                            digest=_hash(a,check); result.compared_bytes+=snap[2]
                        other=_hash(candidate,check); result.compared_bytes+=before[2]
                        if digest==other:
                            if _snapshot(a)!=snap or _snapshot(candidate)!=before:
                                raise OSError('比對期間檔案已變更')
                            result.identical+=1; break
                    n+=1
                    candidate=b.with_name(f'{b.stem} (備份 {n}){b.suffix}')
                    while candidate.relative_to(dst).as_posix().casefold() in reserved:
                        n+=1; candidate=b.with_name(f'{b.stem} (備份 {n}){b.suffix}')
            except BackupStopped: raise
            except (OSError, ValueError) as exc:
                check(); error(a,exc)
            emit(i+1,result.total,a); phase("比對／備份", i+1, result.total, a)
    except BackupStopped as exc:
        result.stopped=str(exc);logging.warning('Backup stopped: %s',exc)
    finally:
        now=time.perf_counter()
        if transfer_started is None: result.scan_seconds=now-scan_started
        else: result.transfer_seconds=now-transfer_started
        result.elapsed_seconds=now-started
        logging.info("Backup summary: total=%d copied=%d identical=%d errors=%d stopped=%s scan=%.3fs transfer=%.3fs elapsed=%.3fs copied_bytes=%d compared_bytes=%d", result.total,result.copied,result.identical,len(result.errors),bool(result.stopped),result.scan_seconds,result.transfer_seconds,result.elapsed_seconds,result.copied_bytes,result.compared_bytes)
    return result
