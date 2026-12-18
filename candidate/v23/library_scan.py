"""Recursive browsing without following links or recovery directories."""

import os, stat
from pathlib import Path
from takeout import reject_links
from organize import RECOVERY, in_recovery, file_identity, check_identity


def scan_files(root, recursive=False, *, cancel=None, progress=None, stat_cache=None, skipped=None):
    """Strict by default; a browse caller may supply a list for denied entries."""
    root = reject_links(root)
    if in_recovery(root):
        raise ValueError("禁止掃描復原區")
    paths = []
    pending = [root]
    # One non-following stat per entry, rather than repeated is_symlink,
    # lstat and is_file calls. In particular Windows DirEntry caches metadata.
    while pending:
        if cancel is not None and cancel.is_set():
            raise ValueError("掃描已取消")
        base = pending.pop()
        try:
            entries = os.scandir(base)
        except PermissionError:
            if skipped is None or base == root:
                raise
            skipped.append(base)
            continue
        with entries:
            while True:
                if cancel is not None and cancel.is_set():
                    raise ValueError("掃描已取消")
                try:
                    entry = next(entries)
                except StopIteration:
                    break
                except PermissionError:
                    if skipped is None or base == root:
                        raise
                    skipped.append(base)
                    break
                if entry.name.casefold() == RECOVERY.casefold():
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                except PermissionError:
                    if skipped is None:
                        raise
                    skipped.append(Path(entry.path))
                    continue
                if stat.S_ISLNK(st.st_mode) or (
                    getattr(st, "st_file_attributes", 0) & 0x400
                ):
                    continue
                p = Path(entry.path)
                if stat.S_ISDIR(st.st_mode):
                    if recursive:
                        pending.append(p)
                elif stat.S_ISREG(st.st_mode):
                    paths.append(p)
                    if stat_cache is not None:
                        stat_cache[str(p)] = (st.st_size, st.st_mtime)
                    if progress:
                        progress(len(paths), 0, p)
    if cancel is not None and cancel.is_set():
        raise ValueError("掃描已取消")
    return sorted(paths, key=lambda p: (p.name.casefold(), str(p).casefold()))


def scan_import_sources(
    sources, destination, extensions, *, cancel=None, progress=None
):
    """Validate all roots before scanning, and scan overlapping roots only once."""
    dest = reject_links(destination).resolve(strict=True)
    if not dest.is_dir() or in_recovery(dest):
        raise ValueError("無效目的資料夾")
    roots = {}
    for source in sources:
        root = reject_links(source).resolve(strict=True)
        if not root.is_dir() or in_recovery(root):
            raise ValueError("無效來源資料夾")
        if root == dest or root in dest.parents or dest in root.parents:
            raise ValueError("來源與目的不可重疊")
        roots[root] = None
    roots = [
        root for root in roots if not any(parent in roots for parent in root.parents)
    ]
    extensions = {ext.casefold() for ext in extensions}
    result = []
    scanned = 0
    for root in roots:

        def report(n, total, p):
            if progress:
                progress(scanned + n, 0, p)

        files = scan_files(
            root, True, cancel=cancel, progress=report if progress else None
        )
        scanned += len(files)
        result.extend(p for p in files if p.suffix.casefold() in extensions)
    if cancel is not None and cancel.is_set():
        raise ValueError("掃描已取消")
    return result


def removal_ranges(keys, removed):
    """Return descending contiguous row ranges (first, count) for a Qt model."""
    ranges = []
    for row, key in enumerate(keys):
        if key not in removed:
            continue
        if ranges and ranges[-1][0] + ranges[-1][1] == row:
            first, count = ranges[-1]
            ranges[-1] = (first, count + 1)
        else:
            ranges.append((row, 1))
    return list(reversed(ranges))


def recycle_files(paths, trash, *, cancel=None, progress=None, preflight_progress=None):
    """Recycle only; keep partial results, stop if source directory identity changes.

    cancel: threading.Event (optional); progress: callback(completed, total, path).
    preflight_progress: optional callback(checked, total, path), before mutation.
    All filesystem operations run in the caller's worker, never touch UI widgets.
    """
    import logging
    import time

    started = time.perf_counter()
    unique = list(dict.fromkeys(paths))
    checked = []
    parents = {}
    identities = {}
    def cancelled_before_change():
        return [], [(Path(raw), "已取消，尚未移除任何檔案") for raw in unique]

    for raw in unique:
        if cancel is not None and cancel.is_set():
            return cancelled_before_change()
        if preflight_progress is not None:
            preflight_progress(len(checked), len(unique), Path(raw))
        if cancel is not None and cancel.is_set():
            return cancelled_before_change()
        p = reject_links(raw)
        if in_recovery(p) or not p.is_file():
            raise ValueError(f"無效檔案：{p}")
        if p.parent not in parents:
            st = p.parent.stat()
            parents[p.parent] = (st.st_dev, st.st_ino)
        identities[p] = file_identity(p)
        checked.append(p)
    if cancel is not None and cancel.is_set():
        return cancelled_before_change()
    if preflight_progress is not None:
        preflight_progress(len(checked), len(unique), None)
    if cancel is not None and cancel.is_set():
        return cancelled_before_change()
    preflight_seconds = time.perf_counter() - started
    logging.info("Recycle preflight: %d files in %.3fs", len(checked), preflight_seconds)
    done = []
    errors = []

    def same_parent(p):
        try:
            st = p.parent.stat()
            return (st.st_dev, st.st_ino) == parents[p.parent]
        except OSError:
            return False

    def stop(i, reason):
        logging.warning("Recycle stopped: %s (%d pending)", reason, len(checked) - i)
        errors.extend((p, reason) for p in checked[i:])

    for i, p in enumerate(checked):
        if cancel is not None and cancel.is_set():
            stop(i, "已取消，未處理")
            break
        if not same_parent(p):
            stop(i, "來源資料夾失聯或已變更，安全停止")
            break
        if progress is not None:
            progress(i, len(checked), p)
        if cancel is not None and cancel.is_set():
            stop(i, "已取消，未處理")
            break
        if not same_parent(p):
            stop(i, "來源資料夾失聯或已變更，安全停止")
            break
        try:
            # Reject replacement or edited files after preflight, without reading content.
            check_identity(p, identities[p])
            try:
                trash(str(p))
            except OSError as exc:
                # Qt on Windows can report a recycle destination collision.
                # Retry once only if the same source and parent still exist.
                collision = (
                    isinstance(exc, FileExistsError)
                    or getattr(exc, "winerror", None) in (80, 183)
                    or str(exc).strip().casefold() == "the file exists."
                )
                if not collision:
                    raise
                if cancel is not None and cancel.wait(0.05):
                    raise ValueError("已取消，未重試回收") from exc
                if cancel is None:
                    import time

                    time.sleep(0.05)
                if not same_parent(p):
                    raise ValueError("來源資料夾失聯或已變更") from exc
                check_identity(p, identities[p])
                if cancel is not None and cancel.is_set():
                    raise ValueError("已取消，未重試回收") from exc
                logging.warning("Retrying recycle collision once: %s", p)
                trash(str(p))
            done.append(p)
        except Exception as e:
            errors.append((p, str(e)))
            logging.warning("Recycle failed: %s: %s (%s, winerror=%s, errno=%s)",
                            p, e, type(e).__name__, getattr(e, "winerror", None),
                            getattr(e, "errno", None))
    if progress is not None:
        progress(len(done) + len(errors), len(checked), None)
    logging.info("Recycle execution: accounted=%d/%d, successful=%d, errors=%d, elapsed=%.3fs",
                 len(done) + len(errors), len(checked), len(done), len(errors),
                 time.perf_counter() - started - preflight_seconds)
    return done, errors
