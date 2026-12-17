"""Read-only, Unicode-aware catalogue lookups; never enumerate unindexed drives."""
from contextlib import closing
import os
import re
import sqlite3
import stat
import unicodedata
from pathlib import Path
from safe_file_engine import SafetyError
from takeout import reject_links
from organize import in_recovery


def search_text(value):
    return unicodedata.normalize('NFKC', value or '').strip().casefold()


def split_tags(value):
    # Accept ASCII and Chinese list delimiters, preserving tag display text.
    return list(dict.fromkeys(t.strip() for t in re.split('[,，、]', value) if t.strip()))


def path_key(path):
    # The catalogue contains resolved absolute paths. Browse scans already reject
    # linked/reparse directories. No per-item filesystem access is needed here.
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def tag_paths(conn, query):
    term = search_text(query)
    if not term:
        return []
    conn.create_function('pm_search_text', 1, search_text, deterministic=True)
    # instr is literal substring matching: %, _, quotes are not wildcards or SQL.
    return [r[0] for r in conn.execute('''
        SELECT DISTINCT p.file_path FROM tags t
        JOIN photo_tags pt ON pt.tag_id=t.tag_id
        JOIN photos p ON p.photo_id=pt.photo_id
        WHERE instr(pm_search_text(t.name), ?) > 0
        ORDER BY p.file_path
    ''', (term,))]


def favorite_paths(conn):
    return {path_key(r[0]) for r in conn.execute('SELECT file_path FROM photos WHERE favorite=1')}


def matching_keys(conn, query):
    return {path_key(p) for p in tag_paths(conn, query)}


def file_matches(path, term, tagged_keys):
    return not term or term in search_text(Path(path).name) or path_key(path) in tagged_keys


def scan_tag_catalog(db_path, query, extensions, protected, cancel=None):
    """Return indexed, readable media and their stats; retain offline DB rows.

    Use a new read-only connection in the worker, never the GUI connection.
    """
    if cancel is not None and cancel.is_set():
        return [], {}, 0
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri()+'?mode=ro', uri=True)) as conn:
        candidates = tag_paths(conn, query)
    root = Path(protected).absolute()
    extensions = set(extensions)
    paths, stats, unavailable = [], {}, 0
    for raw in candidates:
        if cancel is not None and cancel.is_set():
            break
        p = Path(raw)
        if p.suffix.lower() not in extensions:
            continue
        try:
            p = reject_links(p)
            if in_recovery(p) or path_key(root) in {path_key(x) for x in (p,*p.parents)}:
                unavailable += 1
                continue
            st = p.stat()
            if not stat.S_ISREG(st.st_mode):
                unavailable += 1
                continue
        except (OSError, SafetyError, ValueError):
            unavailable += 1
            continue
        paths.append(p)
        stats[str(p)] = (st.st_size, st.st_mtime)
    return paths, stats, unavailable
