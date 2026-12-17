"""Organizer/SQLite metadata consistency and crash-reconciliation regression tests."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from catalog_db import CatalogDatabase
from organize import RecoverableOrganizer, preview_organize
from organize_catalog import reconcile_organize_catalog
from safe_file_engine import SafeFileEngine


class OrganizeCatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.source = self.root / "source"
        self.dest = self.root / "dest"
        self.source.mkdir()
        self.dest.mkdir()
        self.db = CatalogDatabase(self.root / "catalog.sqlite")
        self.addCleanup(self.db.close)
        self.engine = SafeFileEngine(self.root / "state")
        self.organizer = RecoverableOrganizer(self.engine)

    def add_photo(self, path, payload=b"image-data", tags=("family",)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        self.db.register_photo(path, compute_hash_if_missing=True)
        self.db.set_favorite(path, True)
        self.db.set_rating(path, 4)
        self.db.add_tags(path, list(tags))

    def make_plan(self, path, *, native=True):
        return preview_organize([path], self.dest, lambda *_: "renamed.jpg", native=native)

    def assert_metadata(self, path, tags=("family",)):
        row = self.db.get_photo(path)
        self.assertIsNotNone(row)
        self.assertTrue(row["favorite"])
        self.assertEqual(row["rating"], 4)
        self.assertEqual(row["tags"], list(tags))

    def test_native_forward_and_undo_metadata_roundtrip(self):
        old = self.source / "old.jpg"
        self.add_photo(old)
        plan = self.make_plan(old, native=True)
        log, rows = self.organizer.execute(plan)
        new = Path(rows[0]["dest"])
        report = reconcile_organize_catalog(self.db, self.organizer.logs)
        self.assertEqual(report["migrated"], 1)
        self.assertIsNone(self.db.get_photo(old))
        self.assert_metadata(new)
        self.assertEqual(reconcile_organize_catalog(self.db, self.organizer.logs)["migrated"], 0)
        self.organizer.undo(log)
        reverse = reconcile_organize_catalog(self.db, self.organizer.logs)
        self.assertEqual(reverse["migrated"], 1)
        self.assertIsNone(self.db.get_photo(new))
        self.assert_metadata(old)

    def test_native_crash_after_move_before_moved_record(self):
        old = self.source / "old.jpg"
        self.add_photo(old)
        original = self.organizer._append
        def fail_after_native_move(log, record):
            if record.get("event") == "MOVED":
                raise OSError("injected journal interruption")
            original(log, record)
        with patch.object(self.organizer, "_append", side_effect=fail_after_native_move):
            with self.assertRaisesRegex(OSError, "injected"):
                self.organizer.execute(self.make_plan(old, native=True))
        new = self.dest / "renamed.jpg"
        report = reconcile_organize_catalog(self.db, self.organizer.logs)
        self.assertEqual(report["migrated"], 1)
        self.assert_metadata(new)

    def test_cross_volume_forward_and_undo_failure_reconcile(self):
        old = self.source / "old.jpg"
        self.add_photo(old)
        log, rows = self.organizer.execute(self.make_plan(old, native=False))
        new = Path(rows[0]["dest"])
        report = reconcile_organize_catalog(self.db, self.organizer.logs)
        self.assertEqual(report["migrated"], 1)
        self.assert_metadata(new)
        with patch("organize.native_move", side_effect=OSError("locked park")):
            with self.assertRaisesRegex(OSError, "locked park"):
                self.organizer.undo(log)
        reverse = reconcile_organize_catalog(self.db, self.organizer.logs)
        self.assertEqual(reverse["migrated"], 1)
        self.assert_metadata(old)
        self.assertIsNone(self.db.get_photo(new))

    def test_cross_volume_crash_after_source_rename_before_moved(self):
        old = self.source / "old.jpg"
        self.add_photo(old)
        original = self.organizer._append
        def fail_after_cross_move(log, record):
            if record.get("event") == "MOVED":
                raise OSError("injected journal interruption")
            original(log, record)
        with patch.object(self.organizer, "_append", side_effect=fail_after_cross_move):
            with self.assertRaisesRegex(OSError, "injected"):
                self.organizer.execute(self.make_plan(old, native=False))
        new = self.dest / "renamed.jpg"
        report = reconcile_organize_catalog(self.db, self.organizer.logs)
        self.assertEqual(report["migrated"], 1)
        self.assert_metadata(new)

    def test_partial_batch_failure_reconciles_only_completed_file(self):
        first = self.source / "a.jpg"
        second = self.source / "b.jpg"
        self.add_photo(first, b"first", ("first",))
        self.add_photo(second, b"second", ("second",))
        plan = preview_organize([first, second], self.dest, lambda p, i, d: f"new{i}.jpg", native=True)
        import organize as organize_module
        original_move = organize_module.native_move
        calls = [0]
        def fail_second(src, dst, identity):
            calls[0] += 1
            if calls[0] == 2:
                raise OSError("second file locked")
            return original_move(src, dst, identity)
        with patch("organize.native_move", side_effect=fail_second):
            with self.assertRaisesRegex(OSError, "second file locked"):
                self.organizer.execute(plan)
        report = reconcile_organize_catalog(self.db, self.organizer.logs)
        self.assertEqual(report["migrated"], 1)
        self.assert_metadata(self.dest / "new0.jpg", ("first",))
        self.assert_metadata(second, ("second",))
        self.assertIsNone(self.db.get_photo(first))

    def test_destination_stale_metadata_is_archived_not_dropped(self):
        old = self.source / "old.jpg"
        new = self.dest / "renamed.jpg"
        self.add_photo(old, b"source", ("source-tag",))
        self.db.register_photo(new, sha256="0" * 64)
        self.db.set_favorite(new, False)
        self.db.set_rating(new, 2)
        self.db.add_tags(new, ["stale-destination-tag"])
        log, rows = self.organizer.execute(self.make_plan(old, native=True))
        report = reconcile_organize_catalog(self.db, self.organizer.logs)
        self.assertEqual(report["migrated"], 1)
        moved = self.db.get_photo(new)
        self.assertEqual(moved["tags"], ["source-tag"])
        self.assertEqual(report["archived_conflicts"], 1)
        archived = self.db.conn.execute(
            "SELECT tags_json, sha256 FROM catalog_path_conflicts WHERE file_path=?",
            (str(new.resolve()),),
        ).fetchone()
        self.assertIsNotNone(archived)
        self.assertEqual(json.loads(archived["tags_json"]), ["stale-destination-tag"])
        self.assertEqual(archived["sha256"], "0" * 64)
        self.assertTrue(any("封存" in warning for warning in report["warnings"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
    def test_native_undo_crash_after_move_before_undone_record(self):
        old = self.source / "old.jpg"
        self.add_photo(old)
        log, rows = self.organizer.execute(self.make_plan(old, native=True))
        new = Path(rows[0]["dest"])
        reconcile_organize_catalog(self.db, self.organizer.logs)
        original = self.organizer._append
        def fail_undo_end(path, record):
            if record.get("event") == "UNDONE":
                raise OSError("undo journal interrupted")
            original(path, record)
        with patch.object(self.organizer, "_append", side_effect=fail_undo_end):
            with self.assertRaisesRegex(OSError, "undo journal interrupted"):
                self.organizer.undo(log)
        report = reconcile_organize_catalog(self.db, self.organizer.logs)
        self.assertEqual(report["migrated"], 1)
        self.assertIsNone(self.db.get_photo(new))
        self.assert_metadata(old)

    def test_same_asset_destination_metadata_is_merged_and_archived(self):
        old = self.source / "old.jpg"
        new = self.dest / "renamed.jpg"
        self.add_photo(old, b"same-bytes", ("source-tag",))
        digest = self.db.get_photo(old)["sha256"]
        self.db.register_photo(new, sha256=digest)
        self.db.set_favorite(new, True)
        self.db.set_rating(new, 5)
        self.db.add_tags(new, ["destination-tag"])
        self.organizer.execute(self.make_plan(old, native=True))
        report = reconcile_organize_catalog(self.db, self.organizer.logs)
        self.assertEqual(report["migrated"], 1)
        merged = self.db.get_photo(new)
        self.assertEqual(merged["tags"], ["destination-tag", "source-tag"])
        self.assertEqual(merged["rating"], 5)
        self.assertEqual(report["merged_conflicts"], 1)
        archived = self.db.conn.execute(
            "SELECT tags_json FROM catalog_path_conflicts WHERE file_path=?",
            (str(new.resolve()),),
        ).fetchone()
        self.assertEqual(json.loads(archived["tags_json"]), ["destination-tag"])
    def test_replay_skips_filesystem_hash_and_identity_checks(self):
        old = self.source / "old.jpg"
        self.add_photo(old)
        log, rows = self.organizer.execute(self.make_plan(old, native=False))
        first = reconcile_organize_catalog(self.db, self.organizer.logs)
        self.assertEqual(first["migrated"], 1)
        import organize_catalog as module
        with patch.object(module, "check_identity", side_effect=AssertionError("must not restat an applied migration")), patch.object(module, "checked_file", side_effect=AssertionError("must not rehash an applied migration")):
            second = reconcile_organize_catalog(self.db, self.organizer.logs)
        self.assertGreaterEqual(second["already_applied"], 1)
        self.assertFalse(second["warnings"])
    def test_native_journal_identity_mismatch_is_not_migrated(self):
        old=self.source/'old.jpg'
        self.add_photo(old)
        original=self.organizer._append
        def fail_after_move(log,record):
            if record.get('event')=='MOVED':
                raise OSError('simulated journal interruption')
            original(log,record)
        with patch.object(self.organizer,'_append',side_effect=fail_after_move):
            with self.assertRaises(OSError):
                self.organizer.execute(self.make_plan(old,native=True))
        target=self.dest/'renamed.jpg'
        replacement=self.dest/'replacement.jpg'
        replacement.write_bytes(target.read_bytes())
        replacement.replace(target)
        report=reconcile_organize_catalog(self.db,self.organizer.logs)
        self.assertEqual(report['migrated'],0)
        self.assertTrue(report['warnings'])
        self.assertIsNotNone(self.db.get_photo(old))
        self.assertTrue(target.exists())
