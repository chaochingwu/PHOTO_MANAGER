"""Same-directory, no-overwrite rename with catalog transaction. Windows only execution."""

import os, re
from pathlib import Path

_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {
    f"{prefix}{i}" for prefix in ("COM", "LPT") for i in range(1, 10)
}


def plan_names(paths, stems):
    if len(paths) != len(stems):
        raise ValueError("數量不符")
    pairs = []
    occupied = {}
    source_entries = {}
    for src, stem in zip(map(Path, paths), stems):
        if (
            not stem
            or stem.endswith((" ", "."))
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', stem)
            or stem.split(".")[0].upper() in _RESERVED
        ):
            raise ValueError("無效檔名：" + stem)
        dst = src.with_name(stem + src.suffix)
        if str(src) == str(dst):
            continue
        key = os.path.normcase(os.path.abspath(src.parent))
        if key not in occupied:
            with os.scandir(src.parent) as entries:
                source_entries[key] = {entry.name: entry for entry in entries}
            occupied[key] = {name.casefold() for name in source_entries[key]}
        target = dst.name.casefold()
        if target in occupied[key]:
            raise FileExistsError(str(dst))
        entry = source_entries[key].get(src.name)
        if entry is None or not entry.is_file(follow_symlinks=False):
            raise ValueError(str(src))
        occupied[key].add(target)
        pairs.append((src, dst))
    return pairs


def execute(pairs, db, move=None):
    if move is None:
        if os.name != "nt":
            raise RuntimeError("僅支援 Windows 原地改名")
        move = os.rename  # Windows fails if destination exists
    done = []
    try:
        with db.transaction() as conn:
            for src, dst in pairs:
                if src.parent != dst.parent or src.suffix != dst.suffix:
                    raise ValueError("不可移動或變更副檔名")
                old, new = db._norm_path(src), db._norm_path(dst)
                if conn.execute(
                    "SELECT 1 FROM photos WHERE file_path=?", (new,)
                ).fetchone():
                    raise ValueError("目的索引已存在：" + new)
                move(src, dst)
                done.append((src, dst))
                conn.execute(
                    "UPDATE photos SET file_path=? WHERE file_path=?", (new, old)
                )
    except Exception as exc:
        failures = []
        for src, dst in reversed(done):
            try:
                move(dst, src)
            except Exception as err:
                failures.append(str(err))
        if failures:
            raise RuntimeError("部分復原失敗：" + "; ".join(failures)) from exc
        raise
    return done
