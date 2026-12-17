from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence


class CatalogError(Exception):
    pass


class InvalidRatingError(CatalogError):
    pass


def _compute_sha256_readonly(path: Path) -> Optional[str]:
    if not path.exists() or not path.is_file():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class CatalogDatabase:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON;")
        self.conn.execute("PRAGMA journal_mode = WAL;")
        self._init_schema()

    def close(self) -> None:
        if self.conn:
            self.conn.close()

    def __enter__(self) -> "CatalogDatabase":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    @contextmanager
    def transaction(self):
        self.conn.execute("BEGIN;")
        try:
            yield self.conn
            self.conn.execute("COMMIT;")
        except Exception:
            try:
                self.conn.execute("ROLLBACK;")
            except sqlite3.Error:
                pass
            raise

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS photos (
                photo_id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_path TEXT NOT NULL UNIQUE,
                sha256 TEXT,
                favorite INTEGER NOT NULL DEFAULT 0 CHECK (favorite IN (0, 1)),
                rating INTEGER NOT NULL DEFAULT 0 CHECK (rating >= 0 AND rating <= 5),
                updated_at REAL NOT NULL DEFAULT (julianday('now'))
            );

            CREATE TABLE IF NOT EXISTS tags (
                tag_id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE
            );

            CREATE TABLE IF NOT EXISTS photo_tags (
                photo_id INTEGER NOT NULL,
                tag_id INTEGER NOT NULL,
                PRIMARY KEY (photo_id, tag_id),
                FOREIGN KEY (photo_id) REFERENCES photos(photo_id) ON DELETE CASCADE,
                FOREIGN KEY (tag_id) REFERENCES tags(tag_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS catalog_path_migrations (
                migration_id TEXT PRIMARY KEY,
                old_path TEXT NOT NULL,
                new_path TEXT NOT NULL,
                outcome TEXT NOT NULL,
                created_at REAL NOT NULL DEFAULT (julianday('now'))
            );

            CREATE TABLE IF NOT EXISTS duplicate_metadata_migrations (
                migration_id TEXT PRIMARY KEY,
                duplicate_path TEXT NOT NULL,
                keeper_path TEXT NOT NULL,
                recovery_path TEXT NOT NULL DEFAULT '',
                sha256 TEXT NOT NULL,
                outcome TEXT NOT NULL,
                created_at REAL NOT NULL DEFAULT (julianday('now'))
            );

            CREATE TABLE IF NOT EXISTS catalog_path_conflicts (
                conflict_id INTEGER PRIMARY KEY AUTOINCREMENT,
                migration_id TEXT NOT NULL,
                file_path TEXT NOT NULL,
                photo_id INTEGER NOT NULL,
                sha256 TEXT,
                favorite INTEGER NOT NULL,
                rating INTEGER NOT NULL,
                tags_json TEXT NOT NULL,
                archived_at REAL NOT NULL DEFAULT (julianday('now')),
                UNIQUE(migration_id, photo_id)
            );

            CREATE INDEX IF NOT EXISTS idx_photos_favorite ON photos(favorite);
            CREATE INDEX IF NOT EXISTS idx_photos_rating ON photos(rating);
            CREATE INDEX IF NOT EXISTS idx_photos_sha256 ON photos(sha256);
            CREATE INDEX IF NOT EXISTS idx_photo_tags_tag_id ON photo_tags(tag_id);
            """
        )
        # Idempotent schema migration for databases created by an earlier
        # RC build that had duplicate metadata history but no recovery_path.
        columns={row["name"] for row in self.conn.execute("PRAGMA table_info(duplicate_metadata_migrations);").fetchall()}
        if "recovery_path" not in columns:
            self.conn.execute("ALTER TABLE duplicate_metadata_migrations ADD COLUMN recovery_path TEXT NOT NULL DEFAULT '';")

    @staticmethod
    def _norm_path(file_path: Path | str) -> str:
        return str(Path(file_path).resolve())

    @staticmethod
    def _validate_rating(rating: int) -> int:
        if isinstance(rating, bool) or not isinstance(rating, int) or rating < 0 or rating > 5:
            raise InvalidRatingError(f"評等必須為 0 到 5 之間的整數，收到: {rating!r}")
        return rating

    @staticmethod
    def _normalize_tag_name(tag: str) -> str:
        cleaned = tag.strip().lower()
        if not cleaned:
            raise CatalogError("TAG 名稱不可為空白")
        return cleaned

    def register_photo(
        self,
        file_path: Path | str,
        sha256: Optional[str] = None,
        favorite: bool = False,
        rating: int = 0,
        tags: Sequence[str] = (),
        compute_hash_if_missing: bool = False,
    ) -> int:
        rating_val = self._validate_rating(rating)
        norm_p = self._norm_path(file_path)
        digest = sha256 or (_compute_sha256_readonly(Path(file_path)) if compute_hash_if_missing else None)
        fav_int = 1 if favorite else 0

        with self.transaction():
            self.conn.execute(
                """
                INSERT INTO photos (file_path, sha256, favorite, rating, updated_at)
                VALUES (?, ?, ?, ?, julianday('now'))
                ON CONFLICT(file_path) DO UPDATE SET
                    sha256 = COALESCE(excluded.sha256, photos.sha256),
                    updated_at = julianday('now')
                """,
                (norm_p, digest, fav_int, rating_val),
            )
            row = self.conn.execute("SELECT photo_id FROM photos WHERE file_path = ?", (norm_p,)).fetchone()
            photo_id = int(row["photo_id"])
            if tags:
                self._attach_tags_in_tx(photo_id, tags)
        return photo_id

    def _attach_tags_in_tx(self, photo_id: int, tags: Iterable[str]) -> None:
        for raw_tag in tags:
            tname = self._normalize_tag_name(raw_tag)
            self.conn.execute("INSERT OR IGNORE INTO tags (name) VALUES (?);", (tname,))
            trow = self.conn.execute("SELECT tag_id FROM tags WHERE name = ?;", (tname,)).fetchone()
            tag_id = int(trow["tag_id"])
            self.conn.execute(
                "INSERT OR IGNORE INTO photo_tags (photo_id, tag_id) VALUES (?, ?);",
                (photo_id, tag_id),
            )

    def set_favorite(self, file_path: Path | str, favorite: bool) -> None:
        norm_p = self._norm_path(file_path)
        fav_int = 1 if favorite else 0
        with self.transaction():
            self.conn.execute(
                """
                INSERT INTO photos (file_path, favorite, rating, updated_at)
                VALUES (?, ?, 0, julianday('now'))
                ON CONFLICT(file_path) DO UPDATE SET
                    favorite = excluded.favorite,
                    updated_at = julianday('now')
                """,
                (norm_p, fav_int),
            )

    def set_rating(self, file_path: Path | str, rating: int) -> None:
        r_val = self._validate_rating(rating)
        norm_p = self._norm_path(file_path)
        with self.transaction():
            self.conn.execute(
                """
                INSERT INTO photos (file_path, favorite, rating, updated_at)
                VALUES (?, 0, ?, julianday('now'))
                ON CONFLICT(file_path) DO UPDATE SET
                    rating = excluded.rating,
                    updated_at = julianday('now')
                """,
                (norm_p, r_val),
            )

    def add_tags(self, file_path: Path | str, tags: Sequence[str]) -> None:
        photo_id = self.register_photo(file_path)
        with self.transaction():
            self._attach_tags_in_tx(photo_id, tags)

    def remove_tags(self, file_path: Path | str, tags: Sequence[str]) -> None:
        norm_p = self._norm_path(file_path)
        with self.transaction():
            row = self.conn.execute("SELECT photo_id FROM photos WHERE file_path = ?;", (norm_p,)).fetchone()
            if not row:
                return
            photo_id = int(row["photo_id"])
            for raw_tag in tags:
                tname = self._normalize_tag_name(raw_tag)
                self.conn.execute(
                    """
                    DELETE FROM photo_tags
                    WHERE photo_id = ? AND tag_id IN (SELECT tag_id FROM tags WHERE name = ?);
                    """,
                    (photo_id, tname),
                )

    def get_tags_for_paths(self, file_paths: Sequence[Path | str]) -> Dict[str, List[str]]:
        """Return existing tags for a group of photos with one bounded SQL query."""
        norm_paths = list(dict.fromkeys(self._norm_path(p) for p in file_paths))
        result: Dict[str, List[str]] = {p: [] for p in norm_paths}
        if not norm_paths:
            return result
        # Keep each IN clause below conservative SQLite variable limits so a
        # user can safely edit TAGs on large multi-selection batches.
        for offset in range(0, len(norm_paths), 500):
            chunk = norm_paths[offset:offset + 500]
            placeholders = ",".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"""
                SELECT p.file_path, t.name
                FROM photos p
                LEFT JOIN photo_tags pt ON pt.photo_id = p.photo_id
                LEFT JOIN tags t ON t.tag_id = pt.tag_id
                WHERE p.file_path IN ({placeholders})
                ORDER BY p.file_path ASC, t.name COLLATE NOCASE ASC;
                """,
                chunk,
            ).fetchall()
            for row in rows:
                if row["name"] is not None:
                    result[row["file_path"]].append(row["name"])
        return result

    def set_tags(self, file_path: Path | str, tags: Sequence[str]) -> None:
        """Replace one photo's complete TAG set; an empty list clears all TAGs."""
        self.batch_set_tags([file_path], tags)

    def batch_set_tags(self, file_paths: Sequence[Path | str], tags: Sequence[str]) -> int:
        """Atomically replace the complete TAG set for every supplied photo."""
        norm_paths = list(dict.fromkeys(self._norm_path(p) for p in file_paths))
        norm_tags = list(dict.fromkeys(self._normalize_tag_name(t) for t in tags))
        if not norm_paths:
            return 0
        with self.transaction():
            for norm_path in norm_paths:
                self.conn.execute(
                    """
                    INSERT OR IGNORE INTO photos (file_path, favorite, rating, updated_at)
                    VALUES (?, 0, 0, julianday('now'));
                    """,
                    (norm_path,),
                )
                row = self.conn.execute(
                    "SELECT photo_id FROM photos WHERE file_path = ?;", (norm_path,)
                ).fetchone()
                photo_id = int(row["photo_id"])
                self.conn.execute("DELETE FROM photo_tags WHERE photo_id = ?;", (photo_id,))
                if norm_tags:
                    self._attach_tags_in_tx(photo_id, norm_tags)
        return len(norm_paths)

    def batch_update(
        self,
        file_paths: Sequence[Path | str],
        favorite: Optional[bool] = None,
        rating: Optional[int] = None,
        add_tags: Sequence[str] = (),
        remove_tags: Sequence[str] = (),
        simulate_failure_at_index: Optional[int] = None,
    ) -> int:
        if rating is not None:
            self._validate_rating(rating)

        updated_count = 0
        with self.transaction():
            for idx, fp in enumerate(file_paths):
                if simulate_failure_at_index is not None and idx == simulate_failure_at_index:
                    raise CatalogError(f"模擬批次更新於第 {idx} 筆發生失敗，觸發交易回滾")

                norm_p = self._norm_path(fp)
                fav_int = (1 if favorite else 0) if favorite is not None else None
                r_val = rating if rating is not None else None

                self.conn.execute(
                    """
                    INSERT INTO photos (file_path, favorite, rating, updated_at)
                    VALUES (?, COALESCE(?, 0), COALESCE(?, 0), julianday('now'))
                    ON CONFLICT(file_path) DO UPDATE SET
                        favorite = COALESCE(?, photos.favorite),
                        rating = COALESCE(?, photos.rating),
                        updated_at = julianday('now')
                    """,
                    (norm_p, fav_int, r_val, fav_int, r_val),
                )
                row = self.conn.execute("SELECT photo_id FROM photos WHERE file_path = ?;", (norm_p,)).fetchone()
                photo_id = int(row["photo_id"])

                if add_tags:
                    self._attach_tags_in_tx(photo_id, add_tags)

                if remove_tags:
                    for raw_tag in remove_tags:
                        tname = self._normalize_tag_name(raw_tag)
                        self.conn.execute(
                            """
                            DELETE FROM photo_tags
                            WHERE photo_id = ? AND tag_id IN (SELECT tag_id FROM tags WHERE name = ?);
                            """,
                            (photo_id, tname),
                        )

                updated_count += 1

        return updated_count

    def has_path_migration(self, migration_id: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM catalog_path_migrations WHERE migration_id = ?;",
            (str(migration_id),),
        ).fetchone() is not None

    def get_path_migration_outcome(self, migration_id: str) -> Optional[str]:
        row = self.conn.execute(
            "SELECT outcome FROM catalog_path_migrations WHERE migration_id=?;",
            (str(migration_id),),
        ).fetchone()
        return row["outcome"] if row else None

    def has_duplicate_metadata_migration(self, migration_id: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM duplicate_metadata_migrations WHERE migration_id=?;",
            (str(migration_id),),
        ).fetchone() is not None

    def get_duplicate_metadata_outcome(self, migration_id: str) -> Optional[str]:
        row = self.conn.execute(
            "SELECT outcome FROM duplicate_metadata_migrations WHERE migration_id=?;",
            (str(migration_id),),
        ).fetchone()
        return row["outcome"] if row else None

    def merge_duplicate_metadata(
        self,
        duplicate_path: Path | str,
        keeper_path: Path | str,
        recovery_path: Path | str,
        expected_sha256: str,
        *,
        migration_id: str,
    ) -> str:
        """Merge metadata into the keeper and move the duplicate row to its real recovery path."""
        duplicate_norm=self._norm_path(duplicate_path)
        keeper_norm=self._norm_path(keeper_path)
        recovery_norm=self._norm_path(recovery_path)
        digest=str(expected_sha256).lower()
        migration_id=str(migration_id).strip()
        if len({duplicate_norm,keeper_norm,recovery_norm})!=3:
            raise CatalogError("重複檔、保留檔及復原檔路徑不可相同")
        if len(digest)!=64 or any(c not in "0123456789abcdef" for c in digest):
            raise CatalogError("重複媒體 SHA256 無效")
        if not migration_id or len(migration_id)>256:
            raise CatalogError("重複 Metadata 遷移 ID 無效")
        with self.transaction() as conn:
            existing=conn.execute(
                "SELECT outcome FROM duplicate_metadata_migrations WHERE migration_id=?;",
                (migration_id,),
            ).fetchone()
            if existing:
                return existing["outcome"]
            duplicate=conn.execute(
                "SELECT photo_id,sha256,favorite,rating FROM photos WHERE file_path=?;",
                (duplicate_norm,),
            ).fetchone()
            keeper=conn.execute(
                "SELECT photo_id,sha256,favorite,rating FROM photos WHERE file_path=?;",
                (keeper_norm,),
            ).fetchone()
            outcome="NO_DUPLICATE_METADATA"
            if duplicate:
                if duplicate["sha256"] and duplicate["sha256"]!=digest:
                    # Keep the untrusted metadata attached to its old path;
                    # do not merge it into a different, hash-verified asset.
                    outcome="DUPLICATE_HASH_MISMATCH"
                else:
                    duplicate_id=int(duplicate["photo_id"])
                    tag_rows=conn.execute(
                        "SELECT t.name FROM photo_tags pt JOIN tags t ON t.tag_id=pt.tag_id WHERE pt.photo_id=? ORDER BY t.name;",
                        (duplicate_id,),
                    ).fetchall()
                    duplicate_tags=[r["name"] for r in tag_rows]
                    if keeper and keeper["sha256"] and keeper["sha256"]!=digest:
                        keeper_id=int(keeper["photo_id"])
                        keeper_tags=conn.execute(
                            "SELECT t.name FROM photo_tags pt JOIN tags t ON t.tag_id=pt.tag_id WHERE pt.photo_id=? ORDER BY t.name;",
                            (keeper_id,),
                        ).fetchall()
                        conn.execute(
                            """INSERT OR IGNORE INTO catalog_path_conflicts
                               (migration_id,file_path,photo_id,sha256,favorite,rating,tags_json)
                               VALUES (?,?,?,?,?,?,?);""",
                            (migration_id,keeper_norm,keeper_id,keeper["sha256"],int(keeper["favorite"]),int(keeper["rating"]),json.dumps([r["name"] for r in keeper_tags],ensure_ascii=False)),
                        )
                        conn.execute("DELETE FROM photos WHERE photo_id=?;",(keeper_id,))
                        keeper=None
                        outcome="ARCHIVED_KEEPER_STALE_CREATED"
                    if keeper:
                        keeper_id=int(keeper["photo_id"])
                        conn.execute(
                            """UPDATE photos SET favorite=MAX(favorite,?),rating=MAX(rating,?),
                               sha256=COALESCE(?,sha256),updated_at=julianday('now') WHERE photo_id=?;""",
                            (int(duplicate["favorite"]),int(duplicate["rating"]),digest,keeper_id),
                        )
                        self._attach_tags_in_tx(keeper_id,duplicate_tags)
                        if outcome!="ARCHIVED_KEEPER_STALE_CREATED":
                            outcome="MERGED"
                    else:
                        cursor=conn.execute(
                            """INSERT INTO photos(file_path,sha256,favorite,rating,updated_at)
                               VALUES (?,?,?,?,julianday('now'));""",
                            (keeper_norm,digest,int(duplicate["favorite"]),int(duplicate["rating"])),
                        )
                        self._attach_tags_in_tx(int(cursor.lastrowid),duplicate_tags)
                        if outcome!="ARCHIVED_KEEPER_STALE_CREATED":
                            outcome="CREATED_KEEPER"
                    if conn.execute("SELECT 1 FROM photos WHERE file_path=?;",(recovery_norm,)).fetchone():
                        raise CatalogError("復原路徑已有 Metadata 索引，停止重複 Metadata 遷移")
                    conn.execute(
                        "UPDATE photos SET file_path=?,sha256=?,updated_at=julianday('now') WHERE photo_id=?;",
                        (recovery_norm,digest,duplicate_id),
                    )
            conn.execute(
                """INSERT INTO duplicate_metadata_migrations
                   (migration_id,duplicate_path,keeper_path,recovery_path,sha256,outcome)
                   VALUES (?,?,?,?,?,?);""",
                (migration_id,duplicate_norm,keeper_norm,recovery_norm,digest,outcome),
            )
        return outcome

    def _relocate_photo_in_tx(
        self,
        conn,
        old_norm: str,
        new_norm: str,
        migration_id: str,
        expected_sha256: Optional[str] = None,
    ) -> bool:
        applied = conn.execute(
            "SELECT outcome FROM catalog_path_migrations WHERE migration_id=?;",
            (migration_id,),
        ).fetchone()
        if applied:
            return applied["outcome"] != "NO_SOURCE"
        source = conn.execute(
            "SELECT photo_id,sha256,favorite,rating FROM photos WHERE file_path=?;",
            (old_norm,),
        ).fetchone()
        if not source:
            conn.execute(
                "INSERT INTO catalog_path_migrations(migration_id,old_path,new_path,outcome) VALUES (?,?,?,'NO_SOURCE');",
                (migration_id, old_norm, new_norm),
            )
            return False
        source_id = int(source["photo_id"])
        effective_sha = expected_sha256 or source["sha256"]
        destination = conn.execute(
            "SELECT photo_id,sha256,favorite,rating FROM photos WHERE file_path=?;",
            (new_norm,),
        ).fetchone()
        outcome = "MOVED"
        if destination and int(destination["photo_id"]) != source_id:
            destination_id = int(destination["photo_id"])
            tag_rows = conn.execute(
                "SELECT t.name FROM photo_tags pt JOIN tags t ON t.tag_id=pt.tag_id WHERE pt.photo_id=? ORDER BY t.name;",
                (destination_id,),
            ).fetchall()
            destination_tags = [r["name"] for r in tag_rows]
            conn.execute(
                """INSERT OR IGNORE INTO catalog_path_conflicts
                   (migration_id,file_path,photo_id,sha256,favorite,rating,tags_json)
                   VALUES (?,?,?,?,?,?,?);""",
                (migration_id,new_norm,destination_id,destination["sha256"],int(destination["favorite"]),int(destination["rating"]),json.dumps(destination_tags,ensure_ascii=False)),
            )
            if effective_sha and destination["sha256"] and effective_sha == destination["sha256"]:
                conn.execute(
                    "UPDATE photos SET favorite=MAX(favorite,?),rating=MAX(rating,?) WHERE photo_id=?;",
                    (int(destination["favorite"]),int(destination["rating"]),source_id),
                )
                self._attach_tags_in_tx(source_id,destination_tags)
                outcome = "MERGED_DEST_METADATA"
            else:
                outcome = "ARCHIVED_DEST_CONFLICT"
            conn.execute("DELETE FROM photos WHERE photo_id=?;",(destination_id,))
        conn.execute(
            "UPDATE photos SET file_path=?,sha256=COALESCE(?,sha256),updated_at=julianday('now') WHERE photo_id=?;",
            (new_norm,effective_sha,source_id),
        )
        conn.execute(
            "INSERT INTO catalog_path_migrations(migration_id,old_path,new_path,outcome) VALUES (?,?,?,?);",
            (migration_id,old_norm,new_norm,outcome),
        )
        return True

    def relocate_photo(
        self,
        old_path: Path | str,
        new_path: Path | str,
        *,
        migration_id: Optional[str] = None,
        expected_sha256: Optional[str] = None,
    ) -> bool:
        """Atomically relocate one photo's catalog row and retain its metadata."""
        old_norm = self._norm_path(old_path)
        new_norm = self._norm_path(new_path)
        if old_norm == new_norm:
            return True
        migration_id = str(migration_id or uuid.uuid4().hex).strip()
        if not migration_id or len(migration_id) > 256:
            raise CatalogError("Metadata 遷移 ID 無效")
        if expected_sha256 is not None:
            expected_sha256 = str(expected_sha256).lower()
            if len(expected_sha256) != 64 or any(c not in "0123456789abcdef" for c in expected_sha256):
                raise CatalogError("Metadata 遷移 SHA256 無效")
        with self.transaction() as conn:
            return self._relocate_photo_in_tx(conn,old_norm,new_norm,migration_id,expected_sha256)

    def get_photo(self, file_path: Path | str) -> Optional[Dict[str, Any]]:
        norm_p = self._norm_path(file_path)
        row = self.conn.execute(
            "SELECT photo_id, file_path, sha256, favorite, rating FROM photos WHERE file_path = ?;",
            (norm_p,),
        ).fetchone()
        if not row:
            return None
        tag_rows = self.conn.execute(
            """
            SELECT t.name
            FROM photo_tags pt
            JOIN tags t ON pt.tag_id = t.tag_id
            WHERE pt.photo_id = ?
            ORDER BY t.name ASC;
            """,
            (int(row["photo_id"]),),
        ).fetchall()
        return {
            "photo_id": int(row["photo_id"]),
            "file_path": row["file_path"],
            "sha256": row["sha256"],
            "favorite": bool(row["favorite"]),
            "rating": int(row["rating"]),
            "tags": [r["name"] for r in tag_rows],
        }

    def search_photos(
        self,
        tags: Optional[Sequence[str]] = None,
        match_all_tags: bool = True,
        favorite_only: Optional[bool] = None,
        min_rating: Optional[int] = None,
        exact_rating: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        if min_rating is not None:
            self._validate_rating(min_rating)
        if exact_rating is not None:
            self._validate_rating(exact_rating)

        where_clauses: List[str] = []
        params: List[Any] = []

        if favorite_only is not None:
            where_clauses.append("p.favorite = ?")
            params.append(1 if favorite_only else 0)

        if exact_rating is not None:
            where_clauses.append("p.rating = ?")
            params.append(exact_rating)
        elif min_rating is not None:
            where_clauses.append("p.rating >= ?")
            params.append(min_rating)

        norm_tags = [self._normalize_tag_name(t) for t in (tags or [])]
        if norm_tags:
            placeholders = ",".join("?" for _ in norm_tags)
            if match_all_tags:
                where_clauses.append(
                    f"""
                    p.photo_id IN (
                        SELECT pt.photo_id
                        FROM photo_tags pt
                        JOIN tags t ON pt.tag_id = t.tag_id
                        WHERE t.name IN ({placeholders})
                        GROUP BY pt.photo_id
                        HAVING COUNT(DISTINCT t.name) = ?
                    )
                    """
                )
                params.extend(norm_tags)
                params.append(len(norm_tags))
            else:
                where_clauses.append(
                    f"""
                    p.photo_id IN (
                        SELECT DISTINCT pt.photo_id
                        FROM photo_tags pt
                        JOIN tags t ON pt.tag_id = t.tag_id
                        WHERE t.name IN ({placeholders})
                    )
                    """
                )
                params.extend(norm_tags)

        sql = "SELECT p.photo_id, p.file_path, p.sha256, p.favorite, p.rating FROM photos p"
        if where_clauses:
            sql += " WHERE " + " AND ".join(where_clauses)
        sql += " ORDER BY p.photo_id ASC;"

        rows = self.conn.execute(sql, params).fetchall()
        results: List[Dict[str, Any]] = []
        for r in rows:
            trows = self.conn.execute(
                """
                SELECT t.name
                FROM photo_tags pt
                JOIN tags t ON pt.tag_id = t.tag_id
                WHERE pt.photo_id = ?
                ORDER BY t.name ASC;
                """,
                (int(r["photo_id"]),),
            ).fetchall()
            results.append(
                {
                    "photo_id": int(r["photo_id"]),
                    "file_path": r["file_path"],
                    "sha256": r["sha256"],
                    "favorite": bool(r["favorite"]),
                    "rating": int(r["rating"]),
                    "tags": [tr["name"] for tr in trows],
                }
            )
        return results


class TestCatalogDatabase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="pm_catalog_test_")
        self.root = Path(self.tmp.name)
        self.db = CatalogDatabase(self.root / "catalog.sqlite")

    def tearDown(self) -> None:
        self.db.close()
        self.tmp.cleanup()

    def test_01_favorite_rating_tags_and_search(self) -> None:
        p1 = self.root / "p1.jpg"
        p2 = self.root / "p2.jpg"
        p1.write_bytes(b"IMG1_ORIG")
        p2.write_bytes(b"IMG2_ORIG")

        self.db.register_photo(p1, compute_hash_if_missing=True)
        self.db.set_favorite(p1, True)
        self.db.set_rating(p1, 5)
        self.db.add_tags(p1, ["taipei", "sunset", "favorite_trip"])

        self.db.register_photo(p2, compute_hash_if_missing=True)
        self.db.set_favorite(p2, False)
        self.db.set_rating(p2, 2)
        self.db.add_tags(p2, ["taipei", "rain"])

        self.assertEqual(p1.read_bytes(), b"IMG1_ORIG")
        self.assertEqual(p2.read_bytes(), b"IMG2_ORIG")

        found_and = self.db.search_photos(tags=["taipei", "sunset"], match_all_tags=True, min_rating=4)
        self.assertEqual(len(found_and), 1)
        self.assertEqual(found_and[0]["file_path"], str(p1.resolve()))
        self.assertTrue(found_and[0]["favorite"])
        self.assertEqual(found_and[0]["rating"], 5)

        found_or = self.db.search_photos(tags=["sunset", "rain"], match_all_tags=False)
        self.assertEqual(len(found_or), 2)

        with self.assertRaises(InvalidRatingError):
            self.db.set_rating(p1, 6)
        with self.assertRaises(InvalidRatingError):
            self.db.set_rating(p1, -1)

    def test_02_relocate_photo_preserves_metadata_without_modifying_file(self) -> None:
        orig_file = self.root / "old_name.jpg"
        moved_file = self.root / "renamed" / "new_name.jpg"
        moved_file.parent.mkdir(parents=True)
        payload = b"UNCHANGED_PHOTO_BINARY_DATA"
        orig_file.write_bytes(payload)

        self.db.register_photo(orig_file, compute_hash_if_missing=True)
        self.db.set_favorite(orig_file, True)
        self.db.set_rating(orig_file, 4)
        self.db.add_tags(orig_file, ["arch", "2026"])

        orig_file.replace(moved_file)
        self.assertTrue(self.db.relocate_photo(orig_file, moved_file))
        self.assertEqual(moved_file.read_bytes(), payload)

        rec = self.db.get_photo(moved_file)
        self.assertIsNotNone(rec)
        self.assertTrue(rec["favorite"])
        self.assertEqual(rec["rating"], 4)
        self.assertEqual(rec["tags"], ["2026", "arch"])

    def test_03_batch_update_and_rollback_and_bulk_scale(self) -> None:
        paths = [self.root / f"bulk_{i:04d}.jpg" for i in range(200)]
        for p in paths:
            p.write_bytes(b"BULK_IMG")

        self.db.batch_update(paths, favorite=True, rating=3, add_tags=["batch_ok"])
        self.assertEqual(len(self.db.search_photos(tags=["batch_ok"])), 200)

        with self.assertRaises(CatalogError):
            self.db.batch_update(
                paths,
                rating=5,
                add_tags=["rolled_back_tag"],
                simulate_failure_at_index=50,
            )

        self.assertEqual(len(self.db.search_photos(tags=["rolled_back_tag"])), 0)
        sample_rec = self.db.get_photo(paths[0])
        self.assertEqual(sample_rec["rating"], 3)


if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
