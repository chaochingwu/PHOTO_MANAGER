"""Clipboard copy: preflight, verified no-clobber publication, no batch rollback."""
import os
from pathlib import Path
from organize import file_identity, in_recovery
from safe_file_engine import SafetyError
from takeout import reject_links


def copy_clipboard_files(paths, destination, engine, *, cancel=None, progress=None, protected=()):
    """Return completed verified paths and stop reason. Cancel at file boundaries.

    No source deletion or destination rollback, even if publication succeeded
    but the subsequent audit failed. Report that ambiguous result for inspection.
    """
    root = reject_links(destination).resolve(strict=True)
    if not root.is_dir() or in_recovery(root):
        raise SafetyError('目的資料夾無效或位於復原區')
    st = root.stat()
    root_id = (st.st_dev, st.st_ino)
    blocked = tuple(Path(p).resolve() for p in protected)

    def check_root():
        now = reject_links(root).stat()
        if (now.st_dev, now.st_ino) != root_id:
            raise SafetyError('目的資料夾已變更，安全停止')

    def forbidden(p):
        return in_recovery(p) or any(p == x or x in p.parents for x in blocked)

    if forbidden(root):
        raise SafetyError('禁止貼上至軟體內部資料或復原區')
    plan = []
    keys = set()
    for raw in paths:
        if cancel is not None and cancel.is_set():
            return [], '已取消，尚未複製'
        src = reject_links(raw).resolve(strict=True)
        if forbidden(src):
            raise SafetyError('禁止複製軟體內部資料或復原區')
        identity = file_identity(src)
        dst = root / src.name
        key = dst.name.casefold()
        if key in keys or os.path.lexists(dst):
            raise FileExistsError(f'目的同名檔案：{dst}')
        keys.add(key)
        plan.append((src,dst,identity))
    # Case-insensitive collision protection also applies on case-sensitive volumes.
    if keys.intersection(p.name.casefold() for p in root.iterdir()):
        raise FileExistsError('目的資料夾有同名檔案，未執行貼上')
    check_root()
    completed = []
    for src,dst,identity in plan:
        if cancel is not None and cancel.is_set():
            return completed, '已取消；已驗證完成的檔案保留'
        if progress is not None:
            progress(len(completed),len(plan),src)
        try:
            check_root()
            if file_identity(src) != identity:
                raise SafetyError('來源已變更，安全停止')
            if cancel is not None and cancel.is_set():
                return completed, '已取消；已驗證完成的檔案保留'
            engine.safe_copy_or_overwrite(src,dst,allow_overwrite=False)
            completed.append(dst)
        except Exception as exc:
            # Do not delete any destination by pathname: another process may
            # own it now, or the engine may have published before audit failure.
            return completed, f'停止於 {src.name}：{exc}；請核對目的資料夾，未自動刪除任何成品。'
    if progress is not None:
        progress(len(completed),len(plan),None)
    return completed, ''
