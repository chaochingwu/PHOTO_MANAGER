"""
PHOTO_MANAGER V2.3 — T022 共用安全引擎 (safe_file_engine.py)

提供原子性與可稽核的安全檔案操作：
- 禁止未授權的競態覆寫（需明確授權 `allow_overwrite=True` 與一致的預期狀態/版本/雜湊檢查）
- 覆寫操作預設保留可復原的原始檔案備份（快照/備份目錄 + manifest）
- 刪除來源前重新驗證來源與目的檔案的存在性、雜湊一致性與檔案大小
- 操作紀錄（Audit Log）預設持久化至磁碟，不得省略
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


class SafetyError(Exception):
    """安全引擎違規或驗證失敗例外。"""


class RaceConditionError(SafetyError):
    """偵測到未授權覆寫或執行期間發生競態變更。"""


class VerificationError(SafetyError):
    """來源或目的檔案驗證失敗。"""


class OperationType(str, Enum):
    COPY = "COPY"
    MOVE = "MOVE"
    OVERWRITE = "OVERWRITE"
    DELETE = "DELETE"
    RESTORE = "RESTORE"


@dataclass
class FileSnapshot:
    path: str
    exists: bool
    size: Optional[int] = None
    sha256: Optional[str] = None
    mtime_ns: Optional[int] = None


@dataclass
class AuditEntry:
    entry_id: str
    timestamp: float
    operation: str
    status: str
    source_path: Optional[str]
    dest_path: Optional[str]
    backup_path: Optional[str]
    source_sha256: Optional[str]
    dest_sha256: Optional[str]
    details: Dict[str, Any] = field(default_factory=dict)


def compute_sha256(file_path: Path, chunk_size: int = 65536, *, cancel=None) -> str:
    """計算檔案的 SHA-256 十六進位摘要。"""
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        while True:
            if cancel is not None and cancel.is_set():
                raise SafetyError("內容驗證已取消")
            chunk = f.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def capture_snapshot(file_path: Path, include_hash: bool = True) -> FileSnapshot:
    """擷取檔案目前的狀態快照。"""
    if not file_path.exists() or not file_path.is_file():
        return FileSnapshot(path=str(file_path.resolve()), exists=False)
    st = file_path.stat()
    digest = compute_sha256(file_path) if include_hash else None
    return FileSnapshot(
        path=str(file_path.resolve()),
        exists=True,
        size=st.st_size,
        sha256=digest,
        mtime_ns=st.st_mtime_ns,
    )


class AuditLogger:
    """
    操作紀錄持久化元件。
    預設永遠寫入磁碟（JSON Lines），禁止停用持久化。
    """

    def __init__(self, log_file: Path, lock: Optional[threading.RLock] = None):
        self.log_file = Path(log_file)
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        self._lock = lock or threading.RLock()
        if not self.log_file.exists():
            self.log_file.write_text("", encoding="utf-8")

    def append(self, entry: AuditEntry) -> AuditEntry:
        with self._lock:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(asdict(entry), ensure_ascii=False) + "\n"
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())
            return entry

    def read_all(self) -> List[AuditEntry]:
        with self._lock:
            if not self.log_file.exists():
                return []
            entries: List[AuditEntry] = []
            with open(self.log_file, "r", encoding="utf-8") as f:
                for raw_line in f:
                    stripped = raw_line.strip()
                    if not stripped:
                        continue
                    data = json.loads(stripped)
                    entries.append(AuditEntry(**data))
            return entries


class BackupStore:
    """
    可復原備份儲存區。
    覆寫或破壞性操作前，將原始目的檔複製至備份區並記錄復原中繼資料。
    """

    def __init__(self, backup_dir: Path, lock: Optional[threading.RLock] = None):
        self.backup_dir = Path(backup_dir)
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.backup_dir / "backups_manifest.json"
        self._lock = lock or threading.RLock()
        if not self.manifest_path.exists():
            self._write_manifest({})

    def _read_manifest(self) -> Dict[str, Any]:
        if not self.manifest_path.exists():
            return {}
        try:
            return json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}

    def _write_manifest(self, data: Dict[str, Any]) -> None:
        tmp_fd, tmp_name = tempfile.mkstemp(dir=str(self.backup_dir), prefix=".manifest_")
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, self.manifest_path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    def create_backup(self, target_file: Path, reason: str = "overwrite") -> Dict[str, Any]:
        """建立原始檔案的可復原備份，回傳 backup record。"""
        with self._lock:
            if not target_file.exists() or not target_file.is_file():
                raise VerificationError(f"無法備份不存在的檔案: {target_file}")

            backup_id = f"bak_{uuid.uuid4().hex[:12]}"
            orig_resolved = str(target_file.resolve())
            orig_sha256 = compute_sha256(target_file)
            orig_size = target_file.stat().st_size

            safe_suffix = target_file.suffix if target_file.suffix else ".bin"
            stored_name = f"{backup_id}{safe_suffix}"
            stored_path = self.backup_dir / stored_name

            shutil.copy2(str(target_file), str(stored_path))
            stored_sha256 = compute_sha256(stored_path)
            if stored_sha256 != orig_sha256:
                if stored_path.exists():
                    stored_path.unlink()
                raise VerificationError(f"備份檔案雜湊校驗失敗: {target_file}")

            record = {
                "backup_id": backup_id,
                "created_at": time.time(),
                "reason": reason,
                "original_path": orig_resolved,
                "backup_path": str(stored_path.resolve()),
                "sha256": orig_sha256,
                "size": orig_size,
                "restored": False,
            }

            manifest = self._read_manifest()
            manifest[backup_id] = record
            self._write_manifest(manifest)
            return record

    def get_backup(self, backup_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            manifest = self._read_manifest()
            return manifest.get(backup_id)

    def restore_backup(self, backup_id: str, destination: Optional[Path] = None) -> Path:
        """從備份還原原始檔案，並驗證還原後的 SHA-256。"""
        with self._lock:
            manifest = self._read_manifest()
            record = manifest.get(backup_id)
            if not record:
                raise VerificationError(f"找不到備份紀錄: {backup_id}")

            backup_file = Path(record["backup_path"])
            if not backup_file.exists() or not backup_file.is_file():
                raise VerificationError(f"備份實體檔案遺失: {backup_file}")

            actual_bak_hash = compute_sha256(backup_file)
            expected_hash = record["sha256"]
            if actual_bak_hash != expected_hash:
                raise VerificationError(
                    f"備份檔案已損壞，雜湊不符: expected={expected_hash}, actual={actual_bak_hash}"
                )

            target_path = Path(destination) if destination else Path(record["original_path"])
            target_path.parent.mkdir(parents=True, exist_ok=True)

            tmp_fd, tmp_path = tempfile.mkstemp(dir=str(target_path.parent), prefix=".restore_")
            os.close(tmp_fd)
            try:
                shutil.copy2(str(backup_file), tmp_path)
                if compute_sha256(Path(tmp_path)) != expected_hash:
                    raise VerificationError("還原暫存檔雜湊校驗失敗")
                os.replace(tmp_path, str(target_path))
            except Exception:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
                raise

            record["restored"] = True
            record["restored_at"] = time.time()
            record["restored_to"] = str(target_path.resolve())
            manifest[backup_id] = record
            self._write_manifest(manifest)
            return target_path


class SafeFileEngine:
    """
    T022 共用安全檔案引擎。
    """

    def __init__(
        self,
        state_dir: Path,
        audit_log_path: Optional[Path] = None,
        backup_dir: Optional[Path] = None,
    ):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._path_locks: Dict[str, threading.RLock] = {}
        self._path_locks_guard = threading.Lock()

        log_path = Path(audit_log_path) if audit_log_path else (self.state_dir / "audit_log.jsonl")
        bak_path = Path(backup_dir) if backup_dir else (self.state_dir / "backups")

        self.audit = AuditLogger(log_path, lock=self._lock)
        self.backups = BackupStore(bak_path, lock=self._lock)

    def _get_pair_lock(self, *paths: Path) -> List[threading.RLock]:
        keys = sorted({str(p.resolve()) for p in paths})
        locks: List[threading.RLock] = []
        with self._path_locks_guard:
            for k in keys:
                if k not in self._path_locks:
                    self._path_locks[k] = threading.RLock()
                locks.append(self._path_locks[k])
        return locks

    def _record_audit(
        self,
        operation: OperationType,
        status: str,
        source: Optional[Path] = None,
        dest: Optional[Path] = None,
        backup_path: Optional[str] = None,
        source_sha256: Optional[str] = None,
        dest_sha256: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> AuditEntry:
        entry = AuditEntry(
            entry_id=uuid.uuid4().hex,
            timestamp=time.time(),
            operation=operation.value,
            status=status,
            source_path=str(source.resolve()) if source else None,
            dest_path=str(dest.resolve()) if dest else None,
            backup_path=backup_path,
            source_sha256=source_sha256,
            dest_sha256=dest_sha256,
            details=details or {},
        )
        return self.audit.append(entry)

    def verify_source_and_dest_match(
        self,
        source: Path,
        dest: Path,
        expected_source_sha256: Optional[str] = None,
        expected_dest_sha256: Optional[str] = None,
    ) -> Tuple[FileSnapshot, FileSnapshot]:
        """刪除或清理來源前，重新驗證來源檔案與目的檔案狀態與雜湊。"""
        src_snap = capture_snapshot(source, include_hash=True)
        dst_snap = capture_snapshot(dest, include_hash=True)

        if not src_snap.exists:
            raise VerificationError(f"來源檔案不存在，無法完成驗證: {source}")
        if not dst_snap.exists:
            raise VerificationError(f"目的檔案不存在，無法完成驗證: {dest}")

        if expected_source_sha256 and src_snap.sha256 != expected_source_sha256:
            raise RaceConditionError(
                f"來源檔案在操作期間發生變更（競態偵測）: {source} "
                f"expected={expected_source_sha256}, actual={src_snap.sha256}"
            )

        if expected_dest_sha256 and dst_snap.sha256 != expected_dest_sha256:
            raise RaceConditionError(
                f"目的檔案在操作期間發生變更（競態偵測）: {dest} "
                f"expected={expected_dest_sha256}, actual={dst_snap.sha256}"
            )

        if src_snap.size != dst_snap.size or src_snap.sha256 != dst_snap.sha256:
            raise VerificationError(
                f"來源與目的檔案內容不一致，禁止刪除來源: "
                f"src_sha={src_snap.sha256} ({src_snap.size}B), "
                f"dst_sha={dst_snap.sha256} ({dst_snap.size}B)"
            )

        return src_snap, dst_snap

    def safe_copy_or_overwrite(
        self,
        source: Path,
        dest: Path,
        allow_overwrite: bool = False,
        expected_dest_sha256: Optional[str] = None,
        preserve_backup: bool = True,
        on_before_write: Optional[Callable[[], None]] = None,
        expected_source_sha256: Optional[str] = None,
    ) -> Dict[str, Any]:
        """安全複製或覆寫目的檔案。"""
        source = Path(source)
        dest = Path(dest)
        locks = self._get_pair_lock(source, dest)
        for lk in locks:
            lk.acquire()

        try:
            src_snap = capture_snapshot(source, include_hash=True)
            if not src_snap.exists:
                err = VerificationError(f"來源檔案不存在: {source}")
                self._record_audit(
                    OperationType.COPY,
                    "FAILED",
                    source=source,
                    dest=dest,
                    details={"error": str(err)},
                )
                raise err

            if expected_source_sha256 is not None and src_snap.sha256 != expected_source_sha256:
                raise VerificationError("Source changed since preview")

            if source.resolve() == dest.resolve() or (dest.exists() and os.path.samefile(source, dest)):
                raise SafetyError("Source and destination identify the same file")
            for path in (source, dest):
                for part in (path, *path.parents):
                    if part.is_symlink() or (part.exists() and getattr(part.lstat(), "st_file_attributes", 0) & 0x400):
                        raise SafetyError(f"Symlink/reparse point blocked: {part}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(dest.parent).free < src_snap.size:
                raise SafetyError("Insufficient destination space")
            dst_before = capture_snapshot(dest, include_hash=True)
            is_overwrite = dst_before.exists

            if is_overwrite and not allow_overwrite:
                err = RaceConditionError(
                    f"禁止未授權覆寫已存在的目的檔案: {dest} (allow_overwrite=False)"
                )
                self._record_audit(
                    OperationType.OVERWRITE,
                    "BLOCKED_UNAUTHORIZED",
                    source=source,
                    dest=dest,
                    source_sha256=src_snap.sha256,
                    dest_sha256=dst_before.sha256,
                    details={"error": str(err)},
                )
                raise err

            required_dest_hash = (
                expected_dest_sha256
                if expected_dest_sha256 is not None
                else (dst_before.sha256 if is_overwrite else None)
            )
            if (
                is_overwrite
                and required_dest_hash is not None
                and dst_before.sha256 != required_dest_hash
            ):
                err = RaceConditionError(
                    f"目的檔案已被其他程序修改，競態覆寫中止: {dest} "
                    f"expected_dest_sha256={required_dest_hash}, actual={dst_before.sha256}"
                )
                self._record_audit(
                    OperationType.OVERWRITE,
                    "BLOCKED_RACE",
                    source=source,
                    dest=dest,
                    source_sha256=src_snap.sha256,
                    dest_sha256=dst_before.sha256,
                    details={"error": str(err)},
                )
                raise err

            backup_record: Optional[Dict[str, Any]] = None
            if is_overwrite and preserve_backup:
                backup_record = self.backups.create_backup(dest, reason="overwrite")

            if on_before_write is not None:
                on_before_write()

            # 寫入前重新檢查目的檔案是否發生競態變更
            dst_recheck = capture_snapshot(dest, include_hash=True)
            if is_overwrite and required_dest_hash is not None:
                if not dst_recheck.exists or dst_recheck.sha256 != required_dest_hash:
                    err = RaceConditionError(
                        f"寫入前偵測到目的檔案發生競態變更: {dest} "
                        f"expected={required_dest_hash}, actual={dst_recheck.sha256}"
                    )
                    self._record_audit(
                        OperationType.OVERWRITE,
                        "BLOCKED_RACE",
                        source=source,
                        dest=dest,
                        backup_path=backup_record["backup_path"] if backup_record else None,
                        dest_sha256=dst_recheck.sha256,
                        details={"error": str(err)},
                    )
                    raise err

            src_recheck = capture_snapshot(source, include_hash=True)
            if not src_recheck.exists or src_recheck.sha256 != src_snap.sha256:
                err = RaceConditionError(f"複製期間來源檔案發生變更: {source}")
                self._record_audit(
                    OperationType.OVERWRITE if is_overwrite else OperationType.COPY,
                    "FAILED_RACE",
                    source=source,
                    dest=dest,
                    backup_path=backup_record["backup_path"] if backup_record else None,
                    source_sha256=src_snap.sha256,
                    details={"error": str(err)},
                )
                raise err

            tmp_fd, tmp_path = tempfile.mkstemp(dir=str(dest.parent), prefix=".safe_write_")
            os.close(tmp_fd)
            try:
                shutil.copy2(str(source), tmp_path)
                tmp_hash = compute_sha256(Path(tmp_path))
                if tmp_hash != src_recheck.sha256:
                    raise VerificationError(
                        f"寫入暫存檔雜湊不一致: expected={src_recheck.sha256}, actual={tmp_hash}"
                    )
                # Windows FlushFileBuffers requires a writable handle. Make only
                # the staged copy writable if copy2 preserved a read-only mode.
                staged_mode = os.stat(tmp_path).st_mode
                if not staged_mode & stat.S_IWUSR:
                    os.chmod(tmp_path, stat.S_IMODE(staged_mode) | stat.S_IWUSR)
                with open(tmp_path, "r+b") as staged:
                    staged.flush()
                    os.fsync(staged.fileno())
                self._record_audit(OperationType.OVERWRITE if is_overwrite else OperationType.COPY,
                    "PREPARED", source=source, dest=dest,
                    backup_path=backup_record["backup_path"] if backup_record else None,
                    source_sha256=src_recheck.sha256, details={"staged_path": tmp_path})
                if is_overwrite:
                    latest = capture_snapshot(dest, include_hash=True)
                    if not latest.exists or latest.sha256 != required_dest_hash:
                        raise RaceConditionError("Destination changed during staging")
                    os.replace(tmp_path, str(dest))
                else:
                    # Atomic no-clobber publication. Unsupported filesystems fail closed.
                    if os.name == "nt":
                        os.rename(tmp_path, str(dest))
                    else:
                        os.link(tmp_path, str(dest))
                        os.unlink(tmp_path)
            except Exception:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
                raise

            dst_after = capture_snapshot(dest, include_hash=True)
            if dst_after.sha256 != src_recheck.sha256:
                raise VerificationError("Published destination hash mismatch")
            op_type = OperationType.OVERWRITE if is_overwrite else OperationType.COPY
            self._record_audit(
                op_type,
                "SUCCESS",
                source=source,
                dest=dest,
                backup_path=backup_record["backup_path"] if backup_record else None,
                source_sha256=src_recheck.sha256,
                dest_sha256=dst_after.sha256,
                details={
                    "allow_overwrite": allow_overwrite,
                    "backup_id": backup_record["backup_id"] if backup_record else None,
                    "previous_dest_sha256": dst_before.sha256 if is_overwrite else None,
                },
            )

            return {
                "status": "SUCCESS",
                "operation": op_type.value,
                "source_path": str(source.resolve()),
                "dest_path": str(dest.resolve()),
                "sha256": dst_after.sha256,
                "backup_id": backup_record["backup_id"] if backup_record else None,
                "backup_path": backup_record["backup_path"] if backup_record else None,
                "previous_dest_sha256": dst_before.sha256 if is_overwrite else None,
            }
        finally:
            for lk in reversed(locks):
                lk.release()

    def safe_move(
        self,
        source: Path,
        dest: Path,
        allow_overwrite: bool = False,
        expected_dest_sha256: Optional[str] = None,
        preserve_backup: bool = True,
    ) -> Dict[str, Any]:
        """安全搬移檔案並於刪除來源前重新驗證。"""
        source = Path(source)
        dest = Path(dest)
        locks = self._get_pair_lock(source, dest)
        for lk in locks:
            lk.acquire()

        try:
            src_initial = capture_snapshot(source, include_hash=True)
            if not src_initial.exists:
                err = VerificationError(f"來源檔案不存在，無法搬移: {source}")
                self._record_audit(
                    OperationType.MOVE, "FAILED", source=source, dest=dest, details={"error": str(err)}
                )
                raise err

            copy_res = self.safe_copy_or_overwrite(
                source=source,
                dest=dest,
                allow_overwrite=allow_overwrite,
                expected_dest_sha256=expected_dest_sha256,
                preserve_backup=preserve_backup,
            )

            self.verify_source_and_dest_match(
                source=source,
                dest=dest,
                expected_source_sha256=src_initial.sha256,
                expected_dest_sha256=copy_res["sha256"],
            )

            source.unlink()
            if source.exists():
                raise VerificationError(f"來源檔案刪除失敗: {source}")

            self._record_audit(
                OperationType.MOVE,
                "SUCCESS",
                source=source,
                dest=dest,
                backup_path=copy_res.get("backup_path"),
                source_sha256=src_initial.sha256,
                dest_sha256=copy_res["sha256"],
                details={
                    "verified_before_delete": True,
                    "backup_id": copy_res.get("backup_id"),
                },
            )

            return {
                **copy_res,
                "operation": OperationType.MOVE.value,
                "source_deleted": True,
            }
        finally:
            for lk in reversed(locks):
                lk.release()

    def safe_delete_verified_source(
        self,
        source: Path,
        verified_against_dest: Path,
        expected_sha256: Optional[str] = None,
    ) -> Dict[str, Any]:
        """僅在與目的檔案驗證一致後，才刪除來源檔案。"""
        source = Path(source)
        verified_against_dest = Path(verified_against_dest)
        locks = self._get_pair_lock(source, verified_against_dest)
        for lk in locks:
            lk.acquire()

        try:
            src_snap, dst_snap = self.verify_source_and_dest_match(
                source=source,
                dest=verified_against_dest,
                expected_source_sha256=expected_sha256,
                expected_dest_sha256=expected_sha256,
            )
            backup_record = self.backups.create_backup(source, reason="pre_delete_verified")
            source.unlink()

            self._record_audit(
                OperationType.DELETE,
                "SUCCESS",
                source=source,
                dest=verified_against_dest,
                backup_path=backup_record["backup_path"],
                source_sha256=src_snap.sha256,
                dest_sha256=dst_snap.sha256,
                details={
                    "backup_id": backup_record["backup_id"],
                    "verified_dest": str(verified_against_dest.resolve()),
                },
            )

            return {
                "status": "SUCCESS",
                "operation": OperationType.DELETE.value,
                "deleted_path": str(source.resolve()),
                "sha256": src_snap.sha256,
                "backup_id": backup_record["backup_id"],
                "backup_path": backup_record["backup_path"],
            }
        finally:
            for lk in reversed(locks):
                lk.release()

    def restore_backup(self, backup_id: str, destination: Optional[Path] = None) -> Dict[str, Any]:
        """透過安全引擎還原備份檔案並持久化操作紀錄。"""
        with self._lock:
            restored_path = self.backups.restore_backup(backup_id, destination=destination)
            snap = capture_snapshot(restored_path, include_hash=True)
            self._record_audit(
                OperationType.RESTORE,
                "SUCCESS",
                dest=restored_path,
                backup_path=self.backups.get_backup(backup_id)["backup_path"],
                dest_sha256=snap.sha256,
                details={"backup_id": backup_id},
            )
            return {
                "status": "SUCCESS",
                "operation": OperationType.RESTORE.value,
                "restored_path": str(restored_path.resolve()),
                "sha256": snap.sha256,
                "backup_id": backup_id,
            }
