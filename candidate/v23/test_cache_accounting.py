import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image
from thumbnail_cache import ThumbnailCache


class CacheTests(unittest.TestCase):
    def assert_usage(self, cache):
        with cache.connect() as db:
            actual = db.execute(
                "SELECT coalesce(sum(length(png)),0) FROM thumbs"
            ).fetchone()[0]
            self.assertEqual(
                db.execute("SELECT bytes FROM thumb_usage").fetchone()[0], actual
            )
            self.assertLessEqual(actual, cache.max_bytes)

    def test_legacy_refresh_corruption_and_concurrent_eviction(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "cache.db"
            db = sqlite3.connect(path)
            db.execute(
                "CREATE TABLE thumbs(path TEXT,size INTEGER,stamp TEXT,png BLOB,used INTEGER,PRIMARY KEY(path,size))"
            )
            db.execute(
                "INSERT INTO thumbs VALUES ('legacy',32,'old',?,1)", (bytes(128),)
            )
            db.commit()
            db.close()
            paths = [root / f"{i}.png" for i in range(16)]
            for i, p in enumerate(paths):
                Image.new("RGB", (100, 100), (i, 128, 80)).save(p)
            cache = ThumbnailCache(path, 512, persistent=True)
            try:
                self.assert_usage(cache)
                before = cache.get(paths[0], 32)
                with cache.connect() as db:
                    db.execute("UPDATE thumbs SET png=x'00' WHERE path!='legacy'")
                self.assertEqual(before, cache.get(paths[0], 32))
                Image.new("RGB", (300, 200), "yellow").save(paths[0])
                self.assertNotEqual(before, cache.get(paths[0], 32))
                self.assert_usage(cache)
                with ThreadPoolExecutor(3) as pool:
                    self.assertTrue(all(pool.map(lambda p: cache.get(p, 32), paths)))
                self.assert_usage(cache)
                with self.assertRaises(RuntimeError), cache.connect() as db:
                    db.execute("DELETE FROM thumbs")
                    raise RuntimeError("rollback")
                self.assert_usage(cache)
            finally:
                cache.close()
            self.assert_usage(ThumbnailCache(path, 512))
