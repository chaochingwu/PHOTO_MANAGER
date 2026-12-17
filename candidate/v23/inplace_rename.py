"""Same-directory, no-overwrite rename with durable file/catalog journal."""
import json
import os
import re
import uuid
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


def _append_journal(path, record):
    with Path(path).open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def execute(pairs, db, move=None):
    pairs = tuple((Path(src), Path(dst)) for src, dst in pairs)
    if not pairs:
        return []
    if move is None:
        if os.name != "nt":
            raise RuntimeError("僅支援 Windows 原地改名")
        move = os.rename
    from organize import file_identity, check_identity

    journal_dir = Path(db.db_path).parent / "catalog_path_history"
    journal_dir.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    log = journal_dir / (token + ".jsonl")
    _append_journal(log, {"event": "START", "id": token, "count": len(pairs)})
    done = []
    try:
        with db.transaction() as conn:
            for index, (src, dst) in enumerate(pairs):
                if src.parent != dst.parent or src.suffix != dst.suffix:
                    raise ValueError("不可移動或變更副檔名")
                identity = file_identity(src)
                if dst.exists() or dst.is_symlink():
                    raise FileExistsError(str(dst))
                migration_id = f"{token}:{index}"
                record = {
                    "source": str(src.resolve()),
                    "dest": str(dst.resolve()),
                    "identity": identity,
                    "mode": "native",
                    "migration_id": migration_id,
                }
                _append_journal(log, dict(record, event="PREPARED"))
                move(src, dst)
                done.append((src, dst, record))
                check_identity(dst, identity)
                _append_journal(log, dict(record, event="MOVED", dest_identity=file_identity(dst)))
                db._relocate_photo_in_tx(
                    conn, db._norm_path(src), db._norm_path(dst), migration_id
                )
    except Exception as exc:
        failures = []
        for src, dst, record in reversed(done):
            try:
                _append_journal(log, dict(record, event="UNDO_PREPARED"))
                check_identity(dst,record["identity"])
                move(dst, src)
                check_identity(src, record["identity"])
                _append_journal(log, dict(record, event="UNDONE"))
            except Exception as err:
                failures.append(f"{dst} -> {src}: {err}")
        if failures:
            raise RuntimeError(
                "部分復原失敗；請保留檔案及 catalog_path_history Journal："
                + "; ".join(failures)
            ) from exc
        _append_journal(log, {"event": "ROLLED_BACK", "count": len(done)})
        raise
    # The DB transaction has committed; a missing END marker must never
    # trigger a file rollback after the catalog path updates are durable.
    try:
        _append_journal(log, {"event": "END", "count": len(done)})
    except OSError:
        pass
    return [(src, dst) for src, dst, _ in done]
