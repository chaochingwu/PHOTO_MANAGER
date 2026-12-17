"""Crash-safe reconciliation of organizer file journals into SQLite metadata."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from organize import checked_file, check_identity, in_recovery
from safe_file_engine import SafetyError
from takeout import reject_links


def _migration_id(log: Path, direction: str, old: Path, new: Path) -> str:
    raw = "\\0".join((str(log.parent.resolve()), log.name, direction, str(old), str(new)))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _is_reverse(record, events) -> bool:
    names={e.get("event") for e in events}
    if names.intersection({"UNDO_RESTORED","UNDONE"}):
        return True
    if "UNDO_PREPARED" not in names:
        return False
    src=Path(record["source"]);dst=Path(record["dest"])
    if record.get("mode")=="native":
        return src.exists() and not dst.exists()
    park=next((e for e in reversed(events) if e.get("event")=="UNDO_PARK"),None)
    if park and src.exists() and not dst.exists():
        value=park.get("parked")
        return bool(value and Path(value).is_file())
    return False


def _read_log(log: Path):
    records = []
    for number, line in enumerate(log.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except Exception as exc:
            raise ValueError(f"{log.name}:{number} journal JSON 損毀") from exc
        if not isinstance(item, dict):
            raise ValueError(f"{log.name}:{number} journal record 非物件")
        records.append(item)
    return records


def _same_identity(path: Path, expected) -> bool:
    try:
        check_identity(path, expected)
        return True
    except (OSError, ValueError, TypeError, SafetyError):
        return False


def _forward_candidate(record, events):
    src = reject_links(Path(record["source"]))
    dst = reject_links(Path(record["dest"]))
    if in_recovery(src) or in_recovery(dst):
        raise ValueError("organize journal 指向復原區外的非法路徑")
    if src.exists() or not dst.exists():
        return None

    moved = next((e for e in reversed(events) if e.get("event") == "MOVED"), None)
    if record.get("mode") == "native":
        identity = (moved or record).get("dest_identity") or record.get("identity")
        if not identity:
            raise SafetyError("native organize journal 缺少檔案身分")
        if not _same_identity(dst, identity):
            raise SafetyError(f"目的檔案身分已變更，停止 Metadata 遷移：{dst}")
        return src, dst, None

    recovery = reject_links(Path(record["recovery"]))
    if not in_recovery(recovery):
        raise ValueError("跨磁碟整理的 recovery 路徑不合法")
    digest = record.get("sha256")
    if not digest:
        return None
    if moved:
        expected_dest = moved.get("dest_identity")
        if expected_dest:
            if not _same_identity(dst, expected_dest):
                raise SafetyError(f"目的檔案身分已變更，停止 Metadata 遷移：{dst}")
        elif not dst.is_file():
            raise SafetyError(f"Journal 已完成但目的檔不存在：{dst}")
    else:
        # PREPARED without MOVED can be the crash window after source rename.
        # Require both retained recovery original and published destination.
        if not recovery.exists():
            return None
        checked_file(dst, digest)
        checked_file(recovery, digest)
    return src, dst, digest


def _reverse_candidate(record, events):
    src = reject_links(Path(record["source"]))
    dst = reject_links(Path(record["dest"]))
    if in_recovery(src) or in_recovery(dst):
        raise ValueError("organize undo journal 路徑不合法")
    restored = next((e for e in reversed(events) if e.get("event") == "UNDO_RESTORED"), None)
    undone = next((e for e in reversed(events) if e.get("event") == "UNDONE"), None)
    undo_park = next((e for e in reversed(events) if e.get("event") == "UNDO_PARK"), None)
    undo_prepared = any(e.get("event") == "UNDO_PREPARED" for e in events)

    if record.get("mode") == "native":
        if not (restored or undone or undo_prepared):
            return None
        if not src.exists() or dst.exists():
            return None
        identity = record.get("identity")
        if not identity:
            raise SafetyError("native undo journal 缺少檔案身分")
        if not _same_identity(src, identity):
            raise SafetyError(f"復原檔案身分已變更，停止 Metadata 遷移：{src}")
        return dst, src, None

    if restored:
        expected = restored.get("restored_identity")
        if not expected:
            raise SafetyError("UNDO_RESTORED journal 缺少來源身分")
        if not _same_identity(src, expected):
            raise SafetyError(f"復原來源身分已變更，停止 Metadata 遷移：{src}")
        return dst, src, record.get("sha256")

    # Legacy journals did not persist restored_identity. Only a completed
    # UNDONE/park operation with both files hash-verified can be reconciled.
    if (undone or undo_park) and src.exists() and not dst.exists():
        parked_value = (undone or {}).get("parked") or (undo_park or {}).get("parked")
        if not parked_value:
            return None
        parked = reject_links(Path(parked_value))
        digest = record.get("sha256")
        if not digest or not parked.is_file():
            return None
        # Legacy journals lack durable file identities; verify their bytes
        # once before moving metadata. The SQLite migration ledger skips this
        # full-file verification on every later startup.
        checked_file(src, digest)
        checked_file(parked, digest)
        return dst, src, digest
    return None


def reconcile_organize_catalog(db, logs_dir: Path | str) -> dict:
    """Apply verified forward/reverse path migrations once, on the DB-owning thread.

    Uncertain file states are left untouched and returned as warnings. Each DB
    migration and its idempotency ledger entry share one SQLite transaction.
    """
    root = Path(logs_dir)
    report = {"migrated": 0, "no_metadata": 0, "already_applied": 0, "merged_conflicts": 0, "archived_conflicts": 0, "warnings": []}
    if not root.exists():
        return report
    for log in sorted(root.glob("*.jsonl")):
        try:
            records = _read_log(log)
        except Exception as exc:
            report["warnings"].append(f"{log.name}: {exc}")
            continue
        prepared = {}
        events = {}
        for item in records:
            source = item.get("source")
            event = item.get("event")
            if not source or not event:
                continue
            if event == "PREPARED":
                prepared[source] = item
            else:
                events.setdefault(source, []).append(item)
        for source, record in prepared.items():
            try:
                if not record.get("source") or not record.get("dest"):
                    raise ValueError("organize PREPARED record 缺少來源或目的")
                rows = events.get(source, [])
                reverse = _is_reverse(record,rows)
                direction = "reverse" if reverse else "forward"
                old = Path(record["dest"] if reverse else record["source"])
                new = Path(record["source"] if reverse else record["dest"])
                explicit_id=record.get("migration_id")
                key=(str(explicit_id)+(":reverse" if reverse else "")) if explicit_id else _migration_id(log,direction,old,new)
                # Check the durable SQLite ledger before filesystem stat/SHA.
                if db.has_path_migration(key):
                    report["already_applied"] += 1
                    continue
                candidate = _reverse_candidate(record, rows) if reverse else _forward_candidate(record, rows)
                if candidate is None:
                    continue
                candidate_old, candidate_new, digest = candidate
                if candidate_old != old or candidate_new != new:
                    raise ValueError("organize journal migration direction mismatch")
                if db.relocate_photo(old, new, migration_id=key, expected_sha256=digest):
                    report["migrated"] += 1
                    outcome = db.get_path_migration_outcome(key)
                    if outcome == "MERGED_DEST_METADATA":
                        report["merged_conflicts"] += 1
                    elif outcome == "ARCHIVED_DEST_CONFLICT":
                        report["archived_conflicts"] += 1
                        report["warnings"].append(f"{log.name}:{source}: 目的端舊索引已封存；原 Metadata 已保留，請後續核對封存紀錄。")
                else:
                    report["no_metadata"] += 1
            except Exception as exc:
                report["warnings"].append(f"{log.name}:{source}: {exc}")
    return report
