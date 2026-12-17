"""Explicitly approved JPEG capture-date edits; no published photo copies.
Stage and verify before replacing the original pathname. Keep recovery files
on ambiguous publication failures, never silently discard them.
"""
import hashlib
import os
import shutil
import stat
import tempfile
from pathlib import Path
from PIL import Image
from jpeg_metadata import edit_bytes, without_exif, read_values, normalized_date
from safe_file_engine import SafetyError, compute_sha256
from takeout import reject_links
from organize import in_recovery, file_identity, check_identity


def checked(path):
    p = reject_links(path)
    st = p.lstat()
    if (p.suffix.lower() not in ('.jpg', '.jpeg') or in_recovery(p)
            or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1
            or getattr(st, 'st_file_attributes', 0) & 0x401
            or not st.st_mode & stat.S_IWUSR
            or st.st_size > 256 * 1024 * 1024):
        raise SafetyError(f'不支援或唯讀、連結、復原區、超過256MiB：{p}')
    return p


def plan_dates(paths, value):
    value = normalized_date(value)
    if value is None:
        raise SafetyError('必須指定日期')
    rows = []
    seen = set()
    for path in paths:
        p = checked(path)
        key = os.path.normcase(str(p))
        if key in seen:
            raise SafetyError(f'重複來源：{p}')
        seen.add(key)
        identity = file_identity(p)
        old = read_values(p)[0]
        digest = compute_sha256(p)
        check_identity(p, identity)
        rows.append((p, identity, digest, old))
    return rows


def replace_verified(path, staged, backup):
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        fn = ctypes.WinDLL('kernel32', use_last_error=True).ReplaceFileW
        fn.argtypes = [wintypes.LPCWSTR] * 3 + [wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
        fn.restype = wintypes.BOOL
        # No ignore-ACL/merge-error flags. Backup and staging on same volume.
        if not fn(str(path), str(staged), str(backup), 0, None, None):
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        # Linux test path; link retains the original inode until verification.
        os.link(path, backup)
        os.replace(staged, path)


def apply_date(row, value):
    p, identity, digest, old = row
    p = checked(p)
    value = normalized_date(value)
    if value is None:
        raise SafetyError('必須指定日期')
    check_identity(p, identity)
    data = p.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise SafetyError(f'預覽後檔案已變更：{p}')
    if old == value:
        return p, digest, False
    edited = edit_bytes(data, captured=value)
    if without_exif(data) != without_exif(edited):
        raise SafetyError('非 EXIF 資料變更，拒絕寫入')
    new_hash = hashlib.sha256(edited).hexdigest()
    if shutil.disk_usage(p.parent).free < len(edited)*2:
        raise SafetyError('磁碟空間不足')
    work = Path(tempfile.mkdtemp(prefix='.prismora-date-', dir=p.parent))
    staged, backup = work/'edited.tmp', work/'original.bak'
    published = False
    try:
        with staged.open('xb') as f:
            f.write(edited)
            f.flush()
            os.fsync(f.fileno())
        with Image.open(staged) as im:
            im.verify()
        if read_values(staged)[0] != value or compute_sha256(staged) != new_hash:
            raise SafetyError('暫存檔驗證失敗')
        shutil.copystat(p, staged)
        checked(p)
        check_identity(p, identity)
        if compute_sha256(p) != digest:
            raise SafetyError('發布前來源已變更')
        published = True  # replacement may partially succeed even on error
        replace_verified(p, staged, backup)
        if compute_sha256(backup) != digest or compute_sha256(p) != new_hash:
            raise SafetyError('發布後雜湊核對失敗')
        if read_values(p)[0] != value:
            raise SafetyError('發布後日期核對失敗')
        # Preserve backup until both the old and the new bytes are verified.
        backup.unlink()
        work.rmdir()
        return p, new_hash, True
    except Exception as exc:
        if not published:
            shutil.rmtree(work)
            raise
        # Windows ReplaceFileW can move the original to backup even on failure.
        # Do not overwrite a potentially changed destination to recover it.
        if os.name == 'nt' and not p.exists() and backup.is_file():
            try:
                os.rename(backup, p)  # Windows no-clobber rename
            except OSError:
                pass
        raise SafetyError(f'{exc}；停止，保留復原暫存：{work}') from exc


def apply_dates(rows, value, *, cancel=None, progress=None):
    # Verify all preview hashes before changing the first file.
    for p, identity, digest, _ in rows:
        checked(p)
        check_identity(p, identity)
        if compute_sha256(p) != digest:
            raise SafetyError(f'預覽後檔案已變更：{p}')
    done = []
    for row in rows:
        if cancel is not None and cancel.is_set():
            return done, '已取消，未處理的照片保持原樣'
        if progress:
            progress(len(done), len(rows), row[0])
        try:
            done.append(apply_date(row, value))
        except Exception as exc:
            return done, str(exc)
    return done, None
