"""Guarded folder operations for the tree menu; reuse verified backup copying."""
from pathlib import Path
from dataclasses import dataclass
from folder_backup import backup
import re
from takeout import reject_links
from organize import in_recovery
from library_scan import scan_files


def checked_folder(path, *, protected=()):
    p = reject_links(path).resolve(strict=True)
    if not p.is_dir() or in_recovery(p):
        raise ValueError('無效或受保護的資料夾')
    for raw in protected:
        root = Path(raw).resolve()
        if p == root or root in p.parents:
            raise ValueError('不可操作軟體內部資料夾')
    return p


def validate_folder_name(name):
    if (not name.strip() or name in ('.', '..') or name.endswith((' ', '.'))
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or name.split('.')[0].upper() in {'CON','PRN','AUX','NUL','CONIN$','CONOUT$',
                *(f'{x}{i}' for x in ('COM','LPT') for i in '123456789¹²³')}):
        raise ValueError('不合法的資料夾名稱')


def create_child(parent, name, *, protected=()):
    parent = checked_folder(parent, protected=protected)
    validate_folder_name(name)
    target = reject_links(parent / name)
    if in_recovery(target):
        raise ValueError('禁止使用復原區')
    for raw in protected:
        root = Path(raw).resolve()
        if target == root or root in target.parents:
            raise ValueError('不可操作軟體內部資料夾')
    # Windows mkdir itself refuses existing entries, even under a race. Also
    # reject case-insensitive collisions on other platforms for consistent QA.
    if any(x.name.casefold() == name.casefold() for x in parent.iterdir()):
        raise FileExistsError(str(target))
    target.mkdir(exist_ok=False)
    return target


def folder_contents(path, *, protected=(), cancel=None, progress=None):
    root = checked_folder(path, protected=protected)
    # Do not enumerate internal data even if a user selects its ancestor.
    if any(root in Path(raw).resolve().parents for raw in protected):
        raise ValueError('此資料夾包含軟體內部資料；請選擇一般照片資料夾')
    cache = {}
    files = scan_files(root, True, cancel=cancel, progress=progress, stat_cache=cache)
    return len(files), sum(size for size, _ in cache.values())


@dataclass(frozen=True)
class FolderCopyPlan:
    source: Path
    parent: Path
    source_id: tuple
    parent_id: tuple

    @property
    def target(self):
        return self.parent / self.source.name


def _folder_identity(path):
    st = path.stat()
    return st.st_dev, st.st_ino


def plan_folder_copy(source, parent, *, protected=()):
    src = checked_folder(source, protected=protected)
    dst = checked_folder(parent, protected=protected)
    if src == src.parent or src == dst or src in dst.parents:
        raise ValueError('不可複製磁碟根目錄，或將資料夾貼到自己及子資料夾')
    if any(src in Path(raw).resolve().parents for raw in protected):
        raise ValueError('來源包含軟體內部資料')
    if any(p.name.casefold() == src.name.casefold() for p in dst.iterdir()):
        raise FileExistsError(str(dst / src.name))
    return FolderCopyPlan(src, dst, _folder_identity(src), _folder_identity(dst))


def execute_folder_copy(plan, *, protected=(), cancel=None, progress=None):
    # Validate the approved source/parent and destination collision again. Never
    # merge an existing folder, remove source files, or delete a partial result.
    if cancel is not None and cancel.is_set():
        raise ValueError('已取消，尚未建立目的資料夾')
    current = plan_folder_copy(plan.source, plan.parent, protected=protected)
    if current != plan:
        raise ValueError('來源或目的資料夾已變更，請重新確認')
    target = create_child(plan.parent, plan.source.name, protected=protected)
    if _folder_identity(plan.source) != plan.source_id or _folder_identity(plan.parent) != plan.parent_id:
        raise ValueError(f'資料夾已變更，安全停止；請確認新建資料夾：{target}')
    # backup() verifies each published file, preserves empty folders, excludes
    # links/recovery paths, and safely retains any completed output on cancel.
    return target, backup(plan.source, target, cancel=cancel, progress=progress, excluded=protected)
