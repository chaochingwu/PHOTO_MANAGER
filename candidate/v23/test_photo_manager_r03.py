"""
PHOTO_MANAGER V2.3 — R03 完整測試套件 (test_photo_manager_r03.py)
"""

from __future__ import annotations

import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, "/tmp")

from safe_file_engine import (
    RaceConditionError,
    SafeFileEngine,
    VerificationError,
    compute_sha256,
)
from import_export import (
    TAG_GPS_IFD,
    ImportExportManager,
    StagingWorkspace,
    build_exif_tiff_payload,
    build_jpeg_with_exif,
    match_json_sidecars,
    pack_ifd_entry,
    pair_live_photos,
    read_exif_date,
    verify_exif_with_pillow,
)
from folder_sync import (
    ConflictPolicy,
    FolderSyncManager,
)


class TestT022SafeFileEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.engine = SafeFileEngine(state_dir=self.root / "state")
        self.src = self.root / "src.txt"
        self.dst = self.root / "dst.txt"
        self.src.write_bytes(b"new-verified-content-v2.3")
        self.dst.write_bytes(b"original-content-v1.0")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_01_forbid_unauthorized_overwrite(self) -> None:
        with self.assertRaises(RaceConditionError):
            self.engine.safe_copy_or_overwrite(self.src, self.dst, allow_overwrite=False)
        self.assertEqual(self.dst.read_bytes(), b"original-content-v1.0")

    def test_02_detect_race_condition_on_dest_mutation(self) -> None:
        orig_hash = compute_sha256(self.dst)

        def external_race_writer() -> None:
            self.dst.write_bytes(b"concurrent-modified-by-other-process")

        with self.assertRaises(RaceConditionError):
            self.engine.safe_copy_or_overwrite(
                self.src,
                self.dst,
                allow_overwrite=True,
                expected_dest_sha256=orig_hash,
                on_before_write=external_race_writer,
            )

    def test_03_overwrite_preserves_recoverable_backup_and_restores(self) -> None:
        orig_bytes = self.dst.read_bytes()
        orig_hash = compute_sha256(self.dst)

        res = self.engine.safe_copy_or_overwrite(
            self.src,
            self.dst,
            allow_overwrite=True,
            expected_dest_sha256=orig_hash,
            preserve_backup=True,
        )
        self.assertEqual(self.dst.read_bytes(), b"new-verified-content-v2.3")
        self.assertIsNotNone(res["backup_id"])

        restored = self.engine.restore_backup(res["backup_id"], destination=self.dst)
        restored_path = Path(restored["restored_path"])
        self.assertEqual(restored_path.read_bytes(), orig_bytes)
        self.assertEqual(compute_sha256(self.dst), orig_hash)

    def test_04_verify_before_source_deletion_blocks_mismatch(self) -> None:
        mismatched_dst = self.root / "other_dst.txt"
        mismatched_dst.write_bytes(b"different-content")

        with self.assertRaises(VerificationError):
            self.engine.safe_delete_verified_source(self.src, verified_against_dest=mismatched_dst)
        self.assertTrue(self.src.exists())

    def test_05_audit_log_persisted_by_default_across_restarts(self) -> None:
        with self.assertRaises(RaceConditionError):
            self.engine.safe_copy_or_overwrite(self.src, self.dst, allow_overwrite=False)

        reloaded_engine = SafeFileEngine(state_dir=self.root / "state")
        entries = reloaded_engine.audit.read_all()
        self.assertGreaterEqual(len(entries), 1)
        self.assertTrue(any(e.status == "BLOCKED_UNAUTHORIZED" for e in entries))


class TestT007ImportExport(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.engine = SafeFileEngine(state_dir=self.root / "engine_state")
        self.library = self.root / "library"
        self.ie = ImportExportManager(library_dir=self.library, safe_engine=self.engine)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_06_ifd_entry_is_12_bytes_and_gps_uses_gpsinfo_ifd_pointer(self) -> None:
        entry = pack_ifd_entry(TAG_GPS_IFD, 4, 1, 128)
        self.assertEqual(len(entry), 12)
        tag, dtype, count, offset = struct.unpack(">HHII", entry)
        self.assertEqual((tag, dtype, count, offset), (TAG_GPS_IFD, 4, 1, 128))

        tiff_payload = build_exif_tiff_payload(
            make="CanonTest",
            model="EOS-R03",
            datetime_original="2026:12:01 08:15:00",
            gps_coords=(25.0330, 121.5654),
        )
        endian, magic, ifd0_off = struct.unpack(">2sHI", tiff_payload[:8])
        self.assertEqual(endian, b"MM")
        self.assertEqual(magic, 42)
        self.assertEqual(ifd0_off, 8)

        ifd0_count = struct.unpack(">H", tiff_payload[8:10])[0]
        ifd0_tags = {}
        for i in range(ifd0_count):
            start = 10 + i * 12
            raw_ent = tiff_payload[start : start + 12]
            self.assertEqual(len(raw_ent), 12)
            t, dt, cnt, val = struct.unpack(">HHII", raw_ent)
            ifd0_tags[t] = (dt, cnt, val)

        self.assertIn(TAG_GPS_IFD, ifd0_tags)
        gps_dt, gps_cnt, gps_ptr = ifd0_tags[TAG_GPS_IFD]
        self.assertEqual(gps_dt, 4)
        self.assertEqual(gps_cnt, 1)
        self.assertGreater(gps_ptr, 10 + ifd0_count * 12 + 4)
        gps_ifd_entries = struct.unpack(">H", tiff_payload[gps_ptr : gps_ptr + 2])[0]
        self.assertEqual(gps_ifd_entries, 4)

    def test_07_preserve_exif_date_camera_and_jpeg_compression_verified_by_pillow(self) -> None:
        src_jpg = build_jpeg_with_exif(
            self.root / "raw_input" / "IMG_2026.jpg",
            size=(96, 72),
            color=(40, 120, 210),
            make="Fujifilm",
            model="X-T5",
            datetime_original="2026:12:01 14:20:30",
            gps_coords=(24.8387, 121.0177),
            quality=88,
        )
        self.assertEqual(read_exif_date(src_jpg), "2026:12:01 14:20:30")

        imported = self.ie.import_files([src_jpg])
        self.assertEqual(len(imported), 1)
        dest_jpg = Path(imported[0]["dest"])
        self.assertTrue(dest_jpg.exists())
        self.assertEqual(read_exif_date(dest_jpg), "2026:12:01 14:20:30")

        info = verify_exif_with_pillow(dest_jpg)
        self.assertEqual(info["format"], "JPEG")
        self.assertEqual(info["size"], (96, 72))
        self.assertTrue(info["has_exif"])
        self.assertTrue(info["has_gps_pointer_in_ifd0"])
        self.assertEqual(info["ifd0"].get("Make"), "Fujifilm")
        self.assertEqual(info["ifd0"].get("Model"), "X-T5")
        self.assertGreater(len(info["gps"]), 0)

    def test_08_staging_workspace_ownership_and_close_idempotency(self) -> None:
        external_dir = self.root / "external_keep"
        external_dir.mkdir()
        keep_marker = external_dir / "keep.txt"
        keep_marker.write_bytes(b"keep")

        ws_ext = StagingWorkspace(workspace_dir=external_dir)
        ws_ext.close()
        ws_ext.close()
        self.assertTrue(ws_ext.is_closed)
        self.assertTrue(keep_marker.exists())

        ws_own = StagingWorkspace()
        own_path = ws_own.root
        self.assertTrue(own_path.exists())
        ws_own.close()
        ws_own.close()
        self.assertTrue(ws_own.is_closed)
        self.assertFalse(own_path.exists())

    def test_09_json_fuzzy_matching_and_reasonable_test_data(self) -> None:
        m1 = self.root / "vacation_001.jpg"
        m2 = self.root / "vacation_002.jpg"
        m3 = self.root / "completely_unrelated.jpg"
        for m in (m1, m2, m3):
            m.write_bytes(b"fake-media")

        j1 = self.root / "vacation_001.jpg.json"
        j2 = self.root / "vacation-002.json"
        j_noise = self.root / "unrelated_metadata.json"
        for j in (j1, j2, j_noise):
            j.write_text('{"title": "sample"}', encoding="utf-8")

        matched = match_json_sidecars([m1, m2, m3], [j1, j2, j_noise])
        self.assertEqual(matched[str(m1.resolve())], j1)
        self.assertEqual(matched[str(m2.resolve())], j2)
        self.assertIsNone(matched[str(m3.resolve())])

    def test_10_export_selected_and_custom_naming_callback(self) -> None:
        f1 = build_jpeg_with_exif(
            self.root / "a.jpg",
            datetime_original="2026:05:01 09:00:00",
        )
        f2 = build_jpeg_with_exif(
            self.root / "b.jpg",
            datetime_original="2026:05:02 10:00:00",
        )
        f3 = build_jpeg_with_exif(
            self.root / "c.jpg",
            datetime_original="2026:05:03 11:00:00",
        )
        imported = self.ie.import_files([f1, f2, f3])
        selected = [Path(imported[0]["dest"]), Path(imported[2]["dest"])]

        def custom_namer(src_p: Path, idx: int, exif_dt: str | None) -> str:
            day_part = (exif_dt or "00000000")[:10].replace(":", "")
            return f"SEL_{idx:02d}_{day_part}_{src_p.stem}.jpg"

        export_dir = self.root / "exported"
        exported = self.ie.export_selected(
            selected_files=selected,
            export_dir=export_dir,
            naming_callback=custom_namer,
        )
        self.assertEqual(len(exported), 2)
        exported_names = {Path(item["exported_to"]).name for item in exported}
        self.assertIn("SEL_00_20260501_2026-05-01_001.jpg", exported_names)
        self.assertIn("SEL_01_20260503_2026-05-03_003.jpg", exported_names)
        self.assertEqual({Path(item["source"]) for item in exported}, set(selected))

    def test_11_live_photo_pairing_avoids_cross_folder_same_name_collision(self) -> None:
        items = [
            {"path": self.root / "folder_a" / "IMG_100.JPG", "source_group": "folder_a"},
            {"path": self.root / "folder_a" / "IMG_100.MOV", "source_group": "folder_a"},
            {"path": self.root / "folder_b" / "IMG_100.JPG", "source_group": "folder_b"},
            {"path": self.root / "folder_b" / "IMG_999.MOV", "source_group": "folder_b"},
        ]
        pairs = pair_live_photos(items)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["source_group"], "folder_a")
        self.assertEqual(Path(pairs[0]["photo"]).parent.name, "folder_a")
        self.assertEqual(Path(pairs[0]["video"]).parent.name, "folder_a")


class TestT027FolderSync(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src_dir = self.root / "source"
        self.dst_dir = self.root / "dest"
        self.src_dir.mkdir()
        self.dst_dir.mkdir()
        self.engine = SafeFileEngine(state_dir=self.root / "sync_engine_state")
        self.sync_mgr = FolderSyncManager(
            source_dir=self.src_dir,
            dest_dir=self.dst_dir,
            safe_engine=self.engine,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_12_keep_both_sha256_dedup_and_10_repeated_syncs_no_file_growth(self) -> None:
        (self.dst_dir / "photo.jpg").write_bytes(b"dest-version-A")
        (self.src_dir / "photo.jpg").write_bytes(b"source-version-B")

        for _ in range(10):
            self.sync_mgr.sync(policy=ConflictPolicy.KEEP_BOTH)

        dest_files = sorted(p.name for p in self.dst_dir.iterdir() if p.is_file())
        self.assertEqual(dest_files, ["photo (1).jpg", "photo.jpg"])

    def test_13_overwrite_requires_confirmation_and_undo_restores_original_not_deletes(self) -> None:
        orig_data = b"original-dest-content-before-overwrite"
        new_data = b"new-source-content-for-overwrite"
        (self.dst_dir / "doc.txt").write_bytes(orig_data)
        (self.src_dir / "doc.txt").write_bytes(new_data)

        batch_unconfirmed = self.sync_mgr.sync(
            policy=ConflictPolicy.OVERWRITE, confirm_overwrite=False
        )
        self.assertEqual((self.dst_dir / "doc.txt").read_bytes(), orig_data)
        self.assertEqual(batch_unconfirmed.actions[0].action_type, "SKIPPED_UNCONFIRMED")

        batch_confirmed = self.sync_mgr.sync(
            policy=ConflictPolicy.OVERWRITE, confirm_overwrite=True
        )
        self.assertEqual((self.dst_dir / "doc.txt").read_bytes(), new_data)
        self.assertEqual(batch_confirmed.actions[0].action_type, "OVERWRITTEN")

        undo_res = self.sync_mgr.undo(batch_confirmed.batch_id, require_source_unchanged=True)
        self.assertEqual(undo_res["undone_count"], 1)
        self.assertTrue((self.dst_dir / "doc.txt").exists())
        self.assertEqual((self.dst_dir / "doc.txt").read_bytes(), orig_data)

    def test_14_undo_checks_source_existence_and_content_consistency(self) -> None:
        (self.dst_dir / "note.txt").write_bytes(b"before-note")
        (self.src_dir / "note.txt").write_bytes(b"after-note")

        batch = self.sync_mgr.sync(policy=ConflictPolicy.OVERWRITE, confirm_overwrite=True)

        (self.src_dir / "note.txt").write_bytes(b"mutated-source-content")
        with self.assertRaises(RaceConditionError):
            self.sync_mgr.undo(batch.batch_id, require_source_unchanged=True)

        (self.src_dir / "note.txt").write_bytes(b"after-note")
        (self.src_dir / "note.txt").unlink()
        with self.assertRaises(VerificationError):
            self.sync_mgr.undo(batch.batch_id, require_source_unchanged=True)


if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
