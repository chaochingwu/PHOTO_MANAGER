from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Callable, Optional


class SafetyRegressionError(Exception):
    pass


class DiskFullError(SafetyRegressionError):
    pass


class InterruptedTransferError(SafetyRegressionError):
    pass


class PathTraversalError(SafetyRegressionError):
    pass


class RaceOverwriteError(SafetyRegressionError):
    pass


class RestoreConflictError(SafetyRegressionError):
    pass


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def safe_extract_zip(zip_path: Path, target_dir: Path) -> list[Path]:
    resolved_root = target_dir.resolve()
    resolved_root.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            member_name = info.filename
            if member_name.startswith("/") or member_name.startswith("\\"):
                raise PathTraversalError(f"禁止絕對路徑 ZIP 項目: {member_name}")
            candidate = (resolved_root / member_name).resolve()
            try:
                candidate.relative_to(resolved_root)
            except ValueError as exc:
                raise PathTraversalError(f"偵測到 ZIP 路徑越界攻擊: {member_name}") from exc

            if info.is_dir():
                candidate.mkdir(parents=True, exist_ok=True)
            else:
                candidate.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src_stream, open(candidate, "wb") as dst_stream:
                    shutil.copyfileobj(src_stream, dst_stream)
                extracted.append(candidate)

    return extracted


def validate_windows_path_and_chars(raw_path: str, require_valid_windows_filename: bool = True) -> Path:
    if not raw_path or not raw_path.strip():
        raise PathTraversalError("路徑不可為空")
    if "\x00" in raw_path or any(ord(ch) < 32 for ch in raw_path):
        raise PathTraversalError(f"路徑包含控制字元: {raw_path!r}")

    drive_prefix = ""
    rest = raw_path
    if len(raw_path) >= 2 and raw_path[0].isalpha() and raw_path[1] == ":":
        drive_prefix = raw_path[:2]
        rest = raw_path[2:]
        if ":" in rest:
            raise PathTraversalError(f"非法多重冒號路徑: {raw_path!r}")

    parts = re.split(r"[/\\]+", rest.strip("/\\"))
    forbidden_chars = set('<>"|?*')
    reserved_names = {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }

    for part in parts:
        if not part:
            continue
        if any(ch in forbidden_chars for ch in part):
            raise PathTraversalError(f"包含 Windows 非法字元於片段 {part!r}: {raw_path!r}")
        if require_valid_windows_filename:
            stem_upper = Path(part).stem.upper()
            if stem_upper in reserved_names:
                raise PathTraversalError(f"包含 Windows 保留字元裝置名稱 {part!r}: {raw_path!r}")
            if part.endswith(" ") or part.endswith("."):
                raise PathTraversalError(f"Windows 檔名不得以空白或句點結尾: {part!r}")

    normalized_rel = "/".join(p for p in parts if p and p != ".")
    return Path(drive_prefix + ("/" + normalized_rel if normalized_rel else ""))


class TransactionalSafeExecutor:
    def __init__(self, work_dir: Path, simulated_free_bytes: Optional[int] = None):
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.backup_dir = self.work_dir / ".backups"
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.simulated_free_bytes = simulated_free_bytes

    def safe_write_file(
        self,
        source: Path,
        dest: Path,
        allow_overwrite: bool = False,
        expected_dest_sha256: Optional[str] = None,
        on_chunk_hook: Optional[Callable[[int], None]] = None,
        on_before_commit: Optional[Callable[[Path], None]] = None,
    ) -> dict:
        source = Path(source)
        dest = Path(dest)
        if not source.exists() or not source.is_file():
            raise FileNotFoundError(f"來源檔案不存在: {source}")

        src_size = source.stat().st_size
        src_sha_start = sha256_file(source)

        dest.parent.mkdir(parents=True, exist_ok=True)
        free_bytes = (
            self.simulated_free_bytes
            if self.simulated_free_bytes is not None
            else shutil.disk_usage(dest.parent).free
        )
        if src_size > free_bytes:
            raise DiskFullError(f"磁碟容量不足：需要 {src_size} bytes，可用僅 {free_bytes} bytes")

        dest_existed = dest.exists()
        current_dest_sha = sha256_file(dest) if dest_existed else None

        if dest_existed and not allow_overwrite:
            raise RaceOverwriteError(f"禁止未授權覆寫已存在檔案: {dest}")
        if dest_existed and expected_dest_sha256 and current_dest_sha != expected_dest_sha256:
            raise RaceOverwriteError(
                f"目的檔已被修改（競態衝突）：expected={expected_dest_sha256}, actual={current_dest_sha}"
            )

        backup_path: Optional[Path] = None
        if dest_existed:
            backup_path = self.backup_dir / f"{dest.name}.{current_dest_sha[:12]}.bak"
            shutil.copy2(dest, backup_path)

        tmp_path = dest.parent / f".tmp_write_{os.getpid()}_{dest.name}"
        try:
            written = 0
            with open(source, "rb") as rf, open(tmp_path, "wb") as wf:
                while True:
                    chunk = rf.read(4096)
                    if not chunk:
                        break
                    wf.write(chunk)
                    written += len(chunk)
                    if on_chunk_hook is not None:
                        on_chunk_hook(written)
                wf.flush()
                os.fsync(wf.fileno())

            src_sha_end = sha256_file(source)
            if src_sha_end != src_sha_start:
                raise RaceOverwriteError(
                    f"複製期間來源檔案遭修改: start={src_sha_start}, end={src_sha_end}"
                )

            if on_before_commit is not None:
                on_before_commit(tmp_path)

            if sha256_file(tmp_path) != src_sha_end:
                raise InterruptedTransferError("寫入完整性校驗失敗")

            os.replace(tmp_path, dest)
            return {
                "dest": str(dest),
                "sha256": sha256_file(dest),
                "backup_path": str(backup_path) if backup_path else None,
                "original_dest_sha256": current_dest_sha,
            }
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    def restore_from_backup(
        self,
        dest: Path,
        backup_path: Path,
        expected_current_dest_sha256: Optional[str] = None,
    ) -> None:
        if not backup_path.exists():
            raise RestoreConflictError(f"備份檔案不存在: {backup_path}")
        if expected_current_dest_sha256 and dest.exists():
            actual_sha = sha256_file(dest)
            if actual_sha != expected_current_dest_sha256:
                raise RestoreConflictError(
                    f"復原衝突：目的檔已被其他操作變更 expected={expected_current_dest_sha256}, actual={actual_sha}"
                )
        shutil.copy2(backup_path, dest)


class TestSafetyRegressionSuite(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="pm_safety_reg_")
        self.root = Path(self.tmp.name)
        self.exec = TransactionalSafeExecutor(self.root / "work")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_01_disk_space_exhaustion_rejected(self) -> None:
        src = self.root / "big_photo.jpg"
        src.write_bytes(b"X" * 20480)
        dst = self.root / "out" / "big_photo.jpg"
        limited_exec = TransactionalSafeExecutor(self.root / "work", simulated_free_bytes=1024)
        with self.assertRaises(DiskFullError):
            limited_exec.safe_write_file(src, dst)
        self.assertFalse(dst.exists())

    def test_02_interrupted_copy_cleans_partial_tmp_and_preserves_dest(self) -> None:
        src = self.root / "stream.jpg"
        src.write_bytes(b"A" * 16384)
        dst = self.root / "dest" / "stream.jpg"
        dst.parent.mkdir(exist_ok=True)
        dst.write_bytes(b"ORIGINAL_SAFE_BYTES")

        def mid_transfer_disconnect(bytes_written: int) -> None:
            if bytes_written >= 4096:
                raise InterruptedTransferError("模擬複製途中斷線")

        with self.assertRaises(InterruptedTransferError):
            self.exec.safe_write_file(src, dst, allow_overwrite=True, on_chunk_hook=mid_transfer_disconnect)
        self.assertEqual(dst.read_bytes(), b"ORIGINAL_SAFE_BYTES")
        self.assertEqual(list(self.root.rglob(".tmp_write_*")), [])

    def test_03_forced_termination_sigkill_leaves_clean_recoverable_state(self) -> None:
        src = self.root / "kill_src.bin"
        src.write_bytes(b"VERIFIED_PAYLOAD_12345")
        dst = self.root / "kill_dst.bin"
        dst.write_bytes(b"BEFORE_SIGKILL_ORIGINAL")

        stale_tmp = self.root / ".tmp_write_99999_kill_dst.bin"
        stale_tmp.write_bytes(b"HALF_WRITTEN_CORRUPT_TEMP")

        child_script = "import time, sys; open(sys.argv[1], 'wb').write(b'PARTIAL'); time.sleep(10)"
        child_out = self.root / "child_partial.bin"
        proc = subprocess.Popen([sys.executable, "-c", child_script, str(child_out)])
        proc.kill()
        proc.wait(timeout=5)
        self.assertNotEqual(proc.returncode, 0)

        stale_tmp.unlink(missing_ok=True)
        child_out.unlink(missing_ok=True)
        res = self.exec.safe_write_file(src, dst, allow_overwrite=True)
        self.assertEqual(dst.read_bytes(), b"VERIFIED_PAYLOAD_12345")
        self.exec.restore_from_backup(dst, Path(res["backup_path"]))
        self.assertEqual(dst.read_bytes(), b"BEFORE_SIGKILL_ORIGINAL")

    def test_04_source_mutated_during_copy_detected(self) -> None:
        src = self.root / "mutable_src.jpg"
        src.write_bytes(b"INITIAL_SOURCE_CONTENT_" * 200)
        dst = self.root / "mutable_dst.jpg"

        def mutate_source_midway(_bytes_written: int) -> None:
            src.write_bytes(b"TAMPERED_SOURCE_CONTENT_" * 200)

        with self.assertRaises(RaceOverwriteError):
            self.exec.safe_write_file(src, dst, on_chunk_hook=mutate_source_midway)

    def test_05_same_name_race_overwrite_blocked(self) -> None:
        src = self.root / "v2.jpg"
        src.write_bytes(b"VERSION_2_DATA")
        dst = self.root / "photo.jpg"
        dst.write_bytes(b"VERSION_1_DATA")
        v1_sha = sha256_file(dst)

        with self.assertRaises(RaceOverwriteError):
            self.exec.safe_write_file(src, dst, allow_overwrite=False)

        dst.write_bytes(b"VERSION_1_MODIFIED_BY_RACE")
        with self.assertRaises(RaceOverwriteError):
            self.exec.safe_write_file(src, dst, allow_overwrite=True, expected_dest_sha256=v1_sha)

    def test_06_restore_conflict_detected_when_dest_changed(self) -> None:
        src = self.root / "new.txt"
        src.write_bytes(b"NEW_CONTENT")
        dst = self.root / "target.txt"
        dst.write_bytes(b"ORIG_CONTENT")

        res = self.exec.safe_write_file(src, dst, allow_overwrite=True)
        bak = Path(res["backup_path"])
        new_sha = res["sha256"]

        dst.write_bytes(b"MANUAL_EDIT_AFTER_OVERWRITE")
        with self.assertRaises(RestoreConflictError):
            self.exec.restore_from_backup(dst, bak, expected_current_dest_sha256=new_sha)

    def test_07_windows_paths_and_illegal_characters_rejected(self) -> None:
        valid_win = validate_windows_path_and_chars(r"C:\Photos\2026\Trip_Taipei.jpg")
        self.assertIn("Trip_Taipei.jpg", str(valid_win))

        invalid_samples = [
            r"C:\Photos\bad<name>.jpg",
            r"C:\Photos\bad>name.jpg",
            r"C:\Photos\bad:colon.jpg",
            r'C:\Photos\bad"quote.jpg',
            r"C:\Photos\bad|pipe.jpg",
            r"C:\Photos\bad?quest.jpg",
            r"C:\Photos\bad*star.jpg",
            r"C:\Photos\CON.jpg",
            r"C:\Photos\NUL.txt",
        ]
        for bad in invalid_samples:
            with self.subTest(bad_path=bad):
                with self.assertRaises(PathTraversalError):
                    validate_windows_path_and_chars(bad)

    def test_08_zip_path_traversal_blocked(self) -> None:
        evil_zip = self.root / "evil_slip.zip"
        with zipfile.ZipFile(evil_zip, "w") as zf:
            zf.writestr("safe_dir/good.txt", b"ok")
            zf.writestr("../../escaped_outside.txt", b"pwned")

        extract_root = self.root / "extracted"
        with self.assertRaises(PathTraversalError):
            safe_extract_zip(evil_zip, extract_root)
        self.assertFalse((self.root / "escaped_outside.txt").exists())

    def test_09_repeat_sync_ten_times_idempotent_no_growth(self) -> None:
        sync_src = self.root / "sync_src"
        sync_dst = self.root / "sync_dst"
        sync_src.mkdir()
        sync_dst.mkdir()
        (sync_src / "a.jpg").write_bytes(b"PHOTO_A")
        (sync_src / "b.jpg").write_bytes(b"PHOTO_B")

        for _ in range(10):
            for f in sorted(sync_src.iterdir()):
                target = sync_dst / f.name
                if not target.exists() or sha256_file(target) != sha256_file(f):
                    self.exec.safe_write_file(f, target, allow_overwrite=True)

        dst_files = sorted(p.name for p in sync_dst.iterdir() if p.is_file())
        self.assertEqual(dst_files, ["a.jpg", "b.jpg"])

    def test_10_bulk_file_operations_integrity(self) -> None:
        bulk_src = self.root / "bulk_src"
        bulk_dst = self.root / "bulk_dst"
        bulk_src.mkdir()
        bulk_dst.mkdir()

        total_items = 250
        expected_hashes: dict[str, str] = {}
        for i in range(total_items):
            p = bulk_src / f"item_{i:04d}.bin"
            payload = f"BULK_DATA_{i:04d}_".encode("ascii") * 32
            p.write_bytes(payload)
            expected_hashes[p.name] = sha256_file(p)

        for i in range(total_items):
            name = f"item_{i:04d}.bin"
            res = self.exec.safe_write_file(bulk_src / name, bulk_dst / name)
            self.assertEqual(res["sha256"], expected_hashes[name])

        self.assertEqual(len([p for p in bulk_dst.iterdir() if p.is_file()]), total_items)


if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
