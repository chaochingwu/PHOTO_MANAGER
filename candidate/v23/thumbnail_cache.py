"""Bounded persistent thumbnail cache. Only writes the private cache database."""

import io, os, sqlite3, time, threading
from contextlib import contextmanager
from pathlib import Path
from PIL import Image, ImageOps


class ThumbnailCache:
    def __init__(self, path, max_bytes=256 * 1024 * 1024, *, persistent=False):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self._db = (
            sqlite3.connect(self.path, timeout=15, check_same_thread=False)
            if persistent
            else None
        )
        with self.connect() as c:
            mode = c.execute("PRAGMA journal_mode=WAL").fetchone()[0]
            if persistent and mode == "wal":
                # Only regenerated previews live here. A power loss can drop
                # recent cache entries. Never apply this to the photo catalog.
                c.execute("PRAGMA synchronous=NORMAL")
            c.execute(
                "CREATE TABLE IF NOT EXISTS thumbs (path TEXT, size INTEGER, stamp TEXT, png BLOB, used INTEGER, PRIMARY KEY(path,size))"
            )
            # Reconcile older caches on open. All later size changes are atomic
            # with their payload, even when another cache instance writes.
            c.execute("BEGIN IMMEDIATE")
            c.execute("CREATE INDEX IF NOT EXISTS thumbs_used ON thumbs(used)")
            c.execute(
                "CREATE TABLE IF NOT EXISTS thumb_usage (id INTEGER PRIMARY KEY, bytes INTEGER NOT NULL)"
            )
            c.execute(
                "INSERT OR REPLACE INTO thumb_usage SELECT 1, COALESCE(SUM(length(png)),0) FROM thumbs"
            )
            c.execute("""CREATE TRIGGER IF NOT EXISTS thumb_added AFTER INSERT ON thumbs
                         BEGIN UPDATE thumb_usage SET bytes=bytes+length(NEW.png) WHERE id=1; END""")
            c.execute("""CREATE TRIGGER IF NOT EXISTS thumb_removed AFTER DELETE ON thumbs
                         BEGIN UPDATE thumb_usage SET bytes=bytes-length(OLD.png) WHERE id=1; END""")
            c.execute("""CREATE TRIGGER IF NOT EXISTS thumb_changed AFTER UPDATE OF png ON thumbs
                         BEGIN UPDATE thumb_usage SET bytes=bytes+length(NEW.png)-length(OLD.png) WHERE id=1; END""")

    @contextmanager
    def connect(self):
        # Keep the browser's WAL open between requests. Only database access
        # is serialized. Workers still decode images independently.
        with self._lock:
            c = self._db or sqlite3.connect(self.path, timeout=15)
            try:
                with c:
                    yield c
            finally:
                if self._db is None:
                    c.close()

    def close(self):
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    def stamp(self, p):
        s = p.stat()
        return f"{s.st_size}:{s.st_mtime_ns}:{s.st_ctime_ns}:{s.st_ino}:{s.st_dev}"

    def get(self, p, size):
        p = Path(p).absolute()
        size = int(size)
        if size < 1 or size > 1024:
            raise ValueError("invalid thumbnail size")
        key = os.path.normcase(str(p))
        before = self.stamp(p)
        with self.connect() as c:
            row = c.execute(
                "SELECT png FROM thumbs WHERE path=? AND size=? AND stamp=?",
                (key, size, before),
            ).fetchone()
            if row:
                try:
                    with Image.open(io.BytesIO(row[0])) as im:
                        im.verify()
                    c.execute(
                        "UPDATE thumbs SET used=? WHERE path=? AND size=?",
                        (time.time_ns(), key, size),
                    )
                    return row[0]
                except Exception:
                    c.execute("DELETE FROM thumbs WHERE path=? AND size=?", (key, size))
        with Image.open(p) as im:
            im = ImageOps.exif_transpose(im)
            im.thumbnail((size, size))
            im = im.convert("RGBA")
            out = io.BytesIO()
            im.save(out, format="PNG")
            data = out.getvalue()
        if self.stamp(p) != before:
            raise ValueError("來源已變更，請重新整理")
        if len(data) <= self.max_bytes:
            with self.connect() as c:
                c.execute(
                    """INSERT INTO thumbs VALUES (?,?,?,?,?)
                             ON CONFLICT(path,size) DO UPDATE SET
                             stamp=excluded.stamp,png=excluded.png,used=excluded.used""",
                    (key, size, before, data, time.time_ns()),
                )
                total = c.execute(
                    "SELECT bytes FROM thumb_usage WHERE id=1"
                ).fetchone()[0]
                while total > self.max_bytes:
                    rid, n = c.execute(
                        "SELECT rowid,length(png) FROM thumbs ORDER BY used LIMIT 1"
                    ).fetchone()
                    c.execute("DELETE FROM thumbs WHERE rowid=?", (rid,))
                    total -= n
        return data
