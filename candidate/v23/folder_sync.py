"""
PHOTO_MANAGER V2.3 — T027 資料夾同步 (folder_sync.py)
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from safe_file_engine import (
    RaceConditionError,
    SafeFileEngine,
    VerificationError,
    compute_sha256,
)


class ConflictPolicy(str, Enum):
    SKIP = "SKIP"
    OVERWRITE = "OVERWRITE"
    KEEP_BOTH = "KEEP_BOTH"


ConfirmOverwriteCallback = Callable[[Path, Path, str, str], bool]


@dataclass
class SyncActionRecord:
    action_id: str
    rel_path: str
    action_type: str
    source_path: str
    dest_path: str
    source_sha256: str
    dest_before_sha256: Optional[str] = None
    dest_after_sha256: Optional[str] = None
    backup_id: Optional[str] = None
    undone: bool = False


@dataclass
class SyncBatchRecord:
    batch_id: str
    source_dir: str
    dest_dir: str
    policy: str
    actions: List[SyncActionRecord] = field(default_factory=list)


class FolderSyncManager:
    """T027 資料夾同步管理器。"""

    def __init__(
        self,
        source_dir: Path,
        dest_dir: Path,
        safe_engine: SafeFileEngine,
        state_file: Optional[Path] = None,
        confirm_callback: Optional[ConfirmOverwriteCallback] = None,
    ):
        self.source_dir = Path(source_dir)
        self.dest_dir = Path(dest_dir)
        self._validate_roots()
        if not self.source_dir.is_dir() or not self.dest_dir.is_dir():
            raise VerificationError("Both sync roots must exist")
        self.engine = safe_engine
        self.state_file = Path(state_file) if state_file else (self.engine.state_dir / "sync_history.json")
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.confirm_callback = confirm_callback
        self._batches: Dict[str, SyncBatchRecord] = {}
        self._load_state()

    def _validate_roots(self):
        for root in (self.source_dir, self.dest_dir):
            for p in (root, *root.parents):
                if p.is_symlink() or (p.exists() and getattr(p.lstat(), "st_file_attributes", 0) & 0x400):
                    raise VerificationError(f"Reparse point: {p}")
        a, b = self.source_dir.resolve(), self.dest_dir.resolve()
        if a == b or a in b.parents or b in a.parents:
            raise VerificationError("Sync roots overlap")

    def _root_ids(self):
        self._validate_roots()
        ids = []
        for root in (self.source_dir, self.dest_dir):
            st = root.stat()
            if not root.is_dir():
                raise VerificationError(f"Sync root unavailable: {root}")
            ids.append((st.st_dev, st.st_ino))
        return tuple(ids)

    @staticmethod
    def _check_cancel(cancel):
        if cancel is not None and cancel.is_set():
            raise VerificationError("同步已取消；已完成的安全複製保留，未執行的檔案不處理。")

    def _scan(self, root, *, cancel=None, progress=None, phase="掃描資料夾"):
        result = {}
        def report(path):
            if progress:
                progress(phase, len(result), 0, path)
        report(None)
        for directory, dirs, files in os.walk(root, onerror=lambda e: (_ for _ in ()).throw(e)):
            self._check_cancel(cancel)
            dirs[:] = [d for d in dirs if d.casefold() != ".photo_manager_recovery"]
            for name in dirs + files:
                self._check_cancel(cancel)
                p = Path(directory) / name
                if p.is_symlink() or getattr(p.lstat(), "st_file_attributes", 0) & 0x400:
                    raise VerificationError(f"Reparse point: {p}")
            for name in files:
                self._check_cancel(cancel)
                p = Path(directory) / name
                if not p.is_file():
                    raise VerificationError(f"Not a regular file: {p}")
                result[p.relative_to(root).as_posix()] = (p, compute_sha256(p, cancel=cancel))
                report(p)
        self._check_cancel(cancel)
        return result

    def _casefold_path_conflict(self, root: Path, rel_path: str) -> bool:
        """Detect exact or case-only destination collisions on every filesystem."""
        current=Path(root)
        parts=Path(rel_path).parts
        for index,part in enumerate(parts):
            if not current.exists():
                return False
            if not current.is_dir():
                return True
            matches=[entry for entry in current.iterdir() if entry.name.casefold()==part.casefold()]
            if len(matches)>1:
                return True
            if not matches:
                return False
            entry=matches[0]
            if entry.name!=part:
                return True
            if index<len(parts)-1 and not entry.is_dir():
                return True
            current=entry
        return current.exists()

    def preview_supplement(self, *, cancel=None, progress=None):
        root_ids = self._root_ids()
        left = self._scan(self.source_dir, cancel=cancel, progress=progress, phase="比對左側資料夾")
        right = self._scan(self.dest_dir, cancel=cancel, progress=progress, phase="比對右側資料夾")
        left_index={}
        right_index={}
        for rel,item in left.items():
            left_index.setdefault(rel.casefold(),[]).append((rel,item))
        for rel,item in right.items():
            right_index.setdefault(rel.casefold(),[]).append((rel,item))
        rows=[]
        for key in sorted(left_index.keys()|right_index.keys()):
            self._check_cancel(cancel)
            left_items=left_index.get(key,[])
            right_items=right_index.get(key,[])
            names=sorted({rel for rel,_ in left_items+right_items})
            if len(left_items)>1 or len(right_items)>1 or (left_items and right_items and left_items[0][0]!=right_items[0][0]):
                display=names[0] if len(names)==1 else " / ".join(names)
                lh=left_items[0][1][1] if left_items else None
                rh=right_items[0][1][1] if right_items else None
                rows.append((display,"CONFLICT",lh,rh))
            elif left_items and right_items:
                rel,a=left_items[0];_,b=right_items[0]
                rows.append((rel,"IDENTICAL" if a[1]==b[1] else "CONFLICT",a[1],b[1]))
            elif left_items:
                rel,a=left_items[0]
                rows.append((rel,"TO_RIGHT",a[1],None))
            else:
                rel,b=right_items[0]
                rows.append((rel,"TO_LEFT",None,b[1]))
        if self._root_ids() != root_ids:
            raise RaceConditionError("Sync root changed during scan")
        self._check_cancel(cancel)
        self._preview_root_ids = root_ids
        return tuple(rows)

    def execute_supplement(self, preview, *, cancel=None, progress=None):
        self._check_cancel(cancel)
        root_ids = self._root_ids()
        if getattr(self, "_preview_root_ids", root_ids) != root_ids:
            raise RaceConditionError("Sync root changed after preview")
        if tuple(preview) != self.preview_supplement(cancel=cancel, progress=progress):
            raise RaceConditionError("Preview changed; rescan required")
        if self._root_ids() != root_ids:
            raise RaceConditionError("Sync root changed after preview")
        batch = SyncBatchRecord(uuid.uuid4().hex, str(self.source_dir.resolve()), str(self.dest_dir.resolve()), "SUPPLEMENT")
        required = {self.source_dir: 0, self.dest_dir: 0}
        actionable = [row for row in preview if row[1] in ("TO_RIGHT", "TO_LEFT")]
        for rel, action, lh, rh in actionable:
            self._check_cancel(cancel)
            src, dst = (self.source_dir, self.dest_dir) if action == "TO_RIGHT" else (self.dest_dir, self.source_dir)
            required[dst] += (src / rel).stat().st_size
        for root, size in required.items():
            if shutil.disk_usage(root).free < size:
                raise VerificationError("Insufficient capacity")
        self._check_cancel(cancel)
        self._batches[batch.batch_id] = batch
        self._save_state()
        for i, (rel, action, lh, rh) in enumerate(actionable):
            self._check_cancel(cancel)
            src, dst, digest = (self.source_dir / rel, self.dest_dir / rel, lh) if action == "TO_RIGHT" else (self.dest_dir / rel, self.source_dir / rel, rh)
            dst_root = self.dest_dir if action == "TO_RIGHT" else self.source_dir
            if progress:
                progress("安全補充檔案", i, len(actionable), src)
            self._check_cancel(cancel)
            if self._root_ids() != root_ids:
                raise RaceConditionError("Sync root changed during copy")
            if compute_sha256(src, cancel=cancel) != digest or self._casefold_path_conflict(dst_root,dst.relative_to(dst_root).as_posix()):
                raise RaceConditionError("File changed or case-insensitive destination collision after preview")
            self._check_cancel(cancel)
            res = self.engine.safe_copy_or_overwrite(src, dst, allow_overwrite=False, expected_source_sha256=digest)
            batch.actions.append(SyncActionRecord(uuid.uuid4().hex, rel, "COPIED", str(src.resolve()), str(dst.resolve()), digest, dest_after_sha256=res["sha256"]))
            self._save_state()
        if progress:
            progress("安全補充檔案", len(actionable), len(actionable), None)
        return batch

    def _load_state(self) -> None:
        if not self.state_file.exists():
            self._batches = {}
            return
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
            loaded: Dict[str, SyncBatchRecord] = {}
            for b_id, b_data in raw.items():
                actions = [SyncActionRecord(**act) for act in b_data.get("actions", [])]
                loaded[b_id] = SyncBatchRecord(
                    batch_id=b_data["batch_id"],
                    source_dir=b_data["source_dir"],
                    dest_dir=b_data["dest_dir"],
                    policy=b_data["policy"],
                    actions=actions,
                )
            self._batches = loaded
        except Exception:
            self._batches = {}

    def _save_state(self) -> None:
        serializable: Dict[str, Any] = {}
        for b_id, batch in self._batches.items():
            serializable[b_id] = {
                "batch_id": batch.batch_id,
                "source_dir": batch.source_dir,
                "dest_dir": batch.dest_dir,
                "policy": batch.policy,
                "actions": [asdict(a) for a in batch.actions],
            }
        tmp_fd, tmp_path = tempfile.mkstemp(dir=str(self.state_file.parent), prefix=".sync_state_")
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
                json.dump(serializable, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.state_file)
        except Exception:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise

    def _collect_source_files(self) -> List[Path]:
        files: List[Path] = []
        for root, _, filenames in os.walk(self.source_dir):
            for fname in sorted(filenames):
                p = Path(root) / fname
                if p.is_file():
                    files.append(p)
        return files

    def _find_existing_identical_or_candidate(
        self, dest_parent: Path, stem: str, suffix: str, src_sha256: str
    ) -> tuple[Optional[Path], Path]:
        primary = dest_parent / f"{stem}{suffix}"
        if primary.exists() and primary.is_file():
            if compute_sha256(primary) == src_sha256:
                return primary, primary

        idx = 1
        while True:
            candidate = dest_parent / f"{stem} ({idx}){suffix}"
            if not candidate.exists():
                return None, candidate
            if candidate.is_file() and compute_sha256(candidate) == src_sha256:
                return candidate, candidate
            idx += 1

    def _is_overwrite_confirmed(
        self,
        src_file: Path,
        dest_file: Path,
        src_sha: str,
        dst_sha: str,
        confirm_overwrite: bool,
    ) -> bool:
        if self.confirm_callback is not None:
            return bool(self.confirm_callback(src_file, dest_file, src_sha, dst_sha))
        return bool(confirm_overwrite)

    def sync(
        self,
        policy: ConflictPolicy | str = ConflictPolicy.SKIP,
        confirm_overwrite: bool = False,
    ) -> SyncBatchRecord:
        resolved_policy = ConflictPolicy(policy)
        batch_id = f"sync_{uuid.uuid4().hex[:12]}"
        batch = SyncBatchRecord(
            batch_id=batch_id,
            source_dir=str(self.source_dir.resolve()),
            dest_dir=str(self.dest_dir.resolve()),
            policy=resolved_policy.value,
        )

        source_files = self._collect_source_files()
        for src_file in source_files:
            rel = src_file.relative_to(self.source_dir)
            dest_file = self.dest_dir / rel
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            src_sha = compute_sha256(src_file)

            if not dest_file.exists():
                self.engine.safe_copy_or_overwrite(
                    source=src_file,
                    dest=dest_file,
                    allow_overwrite=False,
                    preserve_backup=True,
                )
                batch.actions.append(
                    SyncActionRecord(
                        action_id=uuid.uuid4().hex[:10],
                        rel_path=str(rel),
                        action_type="COPIED",
                        source_path=str(src_file.resolve()),
                        dest_path=str(dest_file.resolve()),
                        source_sha256=src_sha,
                        dest_before_sha256=None,
                        dest_after_sha256=src_sha,
                        backup_id=None,
                    )
                )
                continue

            dst_sha = compute_sha256(dest_file)
            if dst_sha == src_sha:
                batch.actions.append(
                    SyncActionRecord(
                        action_id=uuid.uuid4().hex[:10],
                        rel_path=str(rel),
                        action_type="SKIPPED_IDENTICAL",
                        source_path=str(src_file.resolve()),
                        dest_path=str(dest_file.resolve()),
                        source_sha256=src_sha,
                        dest_before_sha256=dst_sha,
                        dest_after_sha256=dst_sha,
                        backup_id=None,
                    )
                )
                continue

            if resolved_policy == ConflictPolicy.SKIP:
                batch.actions.append(
                    SyncActionRecord(
                        action_id=uuid.uuid4().hex[:10],
                        rel_path=str(rel),
                        action_type="SKIPPED_CONFLICT",
                        source_path=str(src_file.resolve()),
                        dest_path=str(dest_file.resolve()),
                        source_sha256=src_sha,
                        dest_before_sha256=dst_sha,
                        dest_after_sha256=dst_sha,
                        backup_id=None,
                    )
                )
            elif resolved_policy == ConflictPolicy.OVERWRITE:
                confirmed = self._is_overwrite_confirmed(
                    src_file, dest_file, src_sha, dst_sha, confirm_overwrite
                )
                if not confirmed:
                    batch.actions.append(
                        SyncActionRecord(
                            action_id=uuid.uuid4().hex[:10],
                            rel_path=str(rel),
                            action_type="SKIPPED_UNCONFIRMED",
                            source_path=str(src_file.resolve()),
                            dest_path=str(dest_file.resolve()),
                            source_sha256=src_sha,
                            dest_before_sha256=dst_sha,
                            dest_after_sha256=dst_sha,
                            backup_id=None,
                        )
                    )
                    continue

                op_res = self.engine.safe_copy_or_overwrite(
                    source=src_file,
                    dest=dest_file,
                    allow_overwrite=True,
                    expected_dest_sha256=dst_sha,
                    preserve_backup=True,
                )
                batch.actions.append(
                    SyncActionRecord(
                        action_id=uuid.uuid4().hex[:10],
                        rel_path=str(rel),
                        action_type="OVERWRITTEN",
                        source_path=str(src_file.resolve()),
                        dest_path=str(dest_file.resolve()),
                        source_sha256=src_sha,
                        dest_before_sha256=dst_sha,
                        dest_after_sha256=op_res["sha256"],
                        backup_id=op_res.get("backup_id"),
                    )
                )
            elif resolved_policy == ConflictPolicy.KEEP_BOTH:
                identical_existing, candidate_path = self._find_existing_identical_or_candidate(
                    dest_parent=dest_file.parent,
                    stem=dest_file.stem,
                    suffix=dest_file.suffix,
                    src_sha256=src_sha,
                )
                if identical_existing is not None:
                    batch.actions.append(
                        SyncActionRecord(
                            action_id=uuid.uuid4().hex[:10],
                            rel_path=str(rel),
                            action_type="KEPT_BOTH_DEDUP",
                            source_path=str(src_file.resolve()),
                            dest_path=str(identical_existing.resolve()),
                            source_sha256=src_sha,
                            dest_before_sha256=dst_sha,
                            dest_after_sha256=src_sha,
                            backup_id=None,
                        )
                    )
                else:
                    op_res = self.engine.safe_copy_or_overwrite(
                        source=src_file,
                        dest=candidate_path,
                        allow_overwrite=False,
                        preserve_backup=True,
                    )
                    batch.actions.append(
                        SyncActionRecord(
                            action_id=uuid.uuid4().hex[:10],
                            rel_path=str(rel),
                            action_type="KEPT_BOTH",
                            source_path=str(src_file.resolve()),
                            dest_path=str(candidate_path.resolve()),
                            source_sha256=src_sha,
                            dest_before_sha256=dst_sha,
                            dest_after_sha256=op_res["sha256"],
                            backup_id=op_res.get("backup_id"),
                        )
                    )

        self._batches[batch_id] = batch
        self._save_state()
        return batch

    def undo(
        self,
        batch_id: str,
        require_source_unchanged: bool = True,
    ) -> Dict[str, Any]:
        if batch_id not in self._batches:
            raise VerificationError(f"找不到同步批次: {batch_id}")

        batch = self._batches[batch_id]
        undone_actions: List[str] = []

        for act in reversed(batch.actions):
            if act.undone:
                continue
            if act.action_type in ("SKIPPED_IDENTICAL", "SKIPPED_CONFLICT", "SKIPPED_UNCONFIRMED", "KEPT_BOTH_DEDUP"):
                act.undone = True
                undone_actions.append(act.action_id)
                continue

            src_path = Path(act.source_path)
            dst_path = Path(act.dest_path)

            if not src_path.exists() or not src_path.is_file():
                raise VerificationError(
                    f"Undo 失敗：來源檔案已不存在 ({src_path})，無法確保撤銷一致性"
                )
            current_src_sha = compute_sha256(src_path)
            if require_source_unchanged and current_src_sha != act.source_sha256:
                raise RaceConditionError(
                    f"Undo 失敗：來源檔案內容已變更 ({src_path})，"
                    f"expected={act.source_sha256}, actual={current_src_sha}"
                )

            if not dst_path.is_file() or compute_sha256(dst_path) != act.dest_after_sha256:
                raise RaceConditionError("Destination modified; preserve it")

            if act.action_type == "OVERWRITTEN":
                if not act.backup_id:
                    raise VerificationError(f"覆寫動作缺少備份 ID，無法還原原始檔案: {act.action_id}")
                self.engine.restore_backup(act.backup_id, destination=dst_path)
                restored_sha = compute_sha256(dst_path)
                if act.dest_before_sha256 and restored_sha != act.dest_before_sha256:
                    raise VerificationError(
                        f"還原後檔案雜湊與原始檔案不符: expected={act.dest_before_sha256}, actual={restored_sha}"
                    )
            elif act.action_type in ("COPIED", "KEPT_BOTH"):
                if dst_path.exists() and dst_path.is_file():
                    dst_path.unlink()

            act.undone = True
            undone_actions.append(act.action_id)

        self._save_state()
        return {
            "batch_id": batch_id,
            "undone_count": len(undone_actions),
            "undone_action_ids": undone_actions,
        }
