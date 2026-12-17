"""Same-volume move with durable journal and transactional catalog relocation."""
import json
import os
import uuid
from pathlib import Path


def _append(path, record):
    with Path(path).open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def move_files(paths, folder, db, rename=None):
    folder = Path(folder).resolve(strict=True)
    if rename is None:
        if os.name != "nt":
            raise RuntimeError("僅支援 Windows 移動")
        rename = os.rename
    from organize import file_identity, check_identity

    pairs = []
    seen = set()
    occupied = {p.name.casefold() for p in folder.iterdir()}
    destination_device = folder.stat().st_dev
    for src in map(Path, paths):
        if src.is_symlink() or not src.is_file():
            raise ValueError(str(src))
        src = src.resolve(strict=True)
        dst = folder / src.name
        if src.parent == folder:
            raise ValueError("來源與目的資料夾相同")
        if src.stat().st_dev != destination_device:
            raise ValueError("暫不支援跨磁碟移動，請使用複製")
        key = dst.name.casefold()
        if key in seen or key in occupied:
            raise FileExistsError(str(dst))
        seen.add(key)
        pairs.append((src, dst))
    if not pairs:
        return []

    journal_dir = Path(db.db_path).parent / "catalog_path_history"
    journal_dir.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    log = journal_dir / (token + ".jsonl")
    _append(log, {"event": "START", "id": token, "count": len(pairs)})
    done = []
    try:
        with db.transaction() as conn:
            for index, (src, dst) in enumerate(pairs):
                identity = file_identity(src)
                if dst.exists() or dst.is_symlink():
                    raise FileExistsError(str(dst))
                migration_id = f"{token}:{index}"
                record = {
                    "source": str(src),
                    "dest": str(dst),
                    "identity": identity,
                    "mode": "native",
                    "migration_id": migration_id,
                }
                _append(log, dict(record, event="PREPARED"))
                rename(src, dst)
                done.append((src, dst, record))
                check_identity(dst, identity)
                _append(log, dict(record, event="MOVED", dest_identity=file_identity(dst)))
                db._relocate_photo_in_tx(
                    conn, db._norm_path(src), db._norm_path(dst), migration_id
                )
    except Exception as exc:
        failures = []
        for src, dst, record in reversed(done):
            try:
                _append(log, dict(record, event="UNDO_PREPARED"))
                check_identity(dst,record["identity"])
                rename(dst, src)
                check_identity(src, record["identity"])
                _append(log, dict(record, event="UNDONE"))
            except Exception as err:
                failures.append(f"{dst} -> {src}: {err}")
        if failures:
            raise RuntimeError(
                "移動回退失敗；請保留檔案及 catalog_path_history Journal："
                + "; ".join(failures)
            ) from exc
        _append(log, {"event": "ROLLED_BACK", "count": len(done)})
        raise
    # A failed terminal marker is non-fatal after the SQLite transaction
    # commits; never reverse files after their catalog migration is durable.
    try:
        _append(log, {"event": "END", "count": len(done)})
    except OSError:
        pass
    return [(src, dst) for src, dst, _ in done]
