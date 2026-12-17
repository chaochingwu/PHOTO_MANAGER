"""Regression tests for recoverable duplicate cleanup and metadata merge."""
import json
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from catalog_db import CatalogDatabase
from duplicate_recovery import DuplicateRecovery, reconcile_duplicate_metadata
from organize import RECOVERY
from safe_file_engine import SafeFileEngine, compute_sha256, SafetyError


class DuplicateRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.photos=self.root/'photos'
        self.photos.mkdir()
        self.state=self.root/'state'
        self.state.mkdir()
        self.db=CatalogDatabase(self.state/'catalog.sqlite')
        self.addCleanup(self.db.close)
        self.engine=SafeFileEngine(self.state/'operations')
        self.recovery=DuplicateRecovery(self.engine)
        self.keeper=self.photos/'keeper.jpg'
        self.duplicate=self.photos/'duplicate.jpg'
        payload=b'identical-photo-content'
        self.keeper.write_bytes(payload)
        self.duplicate.write_bytes(payload)
        self.digest=compute_sha256(self.keeper)
        self.db.register_photo(self.keeper,sha256=self.digest,favorite=False,rating=1)
        self.db.add_tags(self.keeper,['keeper-tag'])
        self.db.register_photo(self.duplicate,sha256=self.digest,favorite=True,rating=4)
        self.db.add_tags(self.duplicate,['duplicate-tag'])

    def action(self):
        return [(self.duplicate,self.keeper,self.digest)]

    def recovery_path(self,log):
        rows=[json.loads(x) for x in log.read_text(encoding='utf-8').splitlines() if x.strip()]
        return Path(next(x['recovery'] for x in rows if x.get('event')=='PREPARED'))

    def test_execute_creates_recovery_history_and_merges_metadata(self):
        log,moved,errors=self.recovery.execute(self.action(),db=self.db,return_details=True)
        self.assertEqual(moved,[self.duplicate])
        self.assertEqual(errors,[])
        self.assertFalse(self.duplicate.exists())
        self.assertEqual(self.recovery_path(log).read_bytes(),self.keeper.read_bytes())
        keeper=self.db.get_photo(self.keeper)
        self.assertTrue(keeper['favorite'])
        self.assertEqual(keeper['rating'],4)
        self.assertEqual(keeper['tags'],['duplicate-tag','keeper-tag'])
        # Keep the duplicate's original metadata row so Undo restores it intact.
        duplicate=self.db.get_photo(self.duplicate)
        self.assertIsNone(duplicate)
        recovery_row=self.db.get_photo(self.recovery_path(log))
        self.assertEqual(recovery_row['tags'],['duplicate-tag'])
        self.assertIn(log,self.recovery.recent())
        report=reconcile_duplicate_metadata(self.db,self.recovery.logs)
        self.assertGreaterEqual(report['already_applied'],1)
        self.assertFalse(report['warnings'])
        self.assertEqual(self.recovery.undo(log,db=self.db),1)
        self.assertEqual(self.duplicate.read_bytes(),self.keeper.read_bytes())
        self.assertEqual(self.db.get_photo(self.duplicate)['tags'],['duplicate-tag'])
        self.assertIsNone(self.db.get_photo(self.recovery_path(log)))

    def test_crash_after_move_before_moved_event_reconciles_metadata(self):
        original=self.recovery._append
        def interrupted(log,row):
            if row.get('event')=='MOVED':
                raise OSError('simulated crash after move')
            original(log,row)
        with patch.object(self.recovery,'_append',side_effect=interrupted):
            log,moved,errors=self.recovery.execute(self.action(),db=self.db,return_details=True)
        self.assertEqual(moved,[self.duplicate])
        self.assertTrue(errors)
        self.assertFalse(self.duplicate.exists())
        self.assertTrue(self.recovery_path(log).exists())
        self.assertEqual(self.db.get_photo(self.keeper)['tags'],['keeper-tag'])
        report=reconcile_duplicate_metadata(self.db,self.recovery.logs)
        self.assertEqual(report['merged'],1)
        self.assertEqual(self.db.get_photo(self.keeper)['tags'],['duplicate-tag','keeper-tag'])
        self.assertIsNone(self.db.get_photo(self.duplicate))
        self.assertIsNotNone(self.db.get_photo(self.recovery_path(log)))

    def test_keeper_stale_hash_is_archived_before_rebuild(self):
        self.db.conn.execute("UPDATE photos SET sha256=? WHERE file_path=?;",('0'*64,str(self.keeper.resolve())))
        self.db.add_tags(self.keeper,['stale-keeper-tag'])
        log,moved,errors=self.recovery.execute(self.action(),db=self.db,return_details=True)
        self.assertEqual(moved,[self.duplicate])
        self.assertTrue(errors)
        keeper=self.db.get_photo(self.keeper)
        self.assertEqual(keeper['tags'],['duplicate-tag'])
        archived=self.db.conn.execute(
            "SELECT tags_json FROM catalog_path_conflicts WHERE file_path=?",
            (str(self.keeper.resolve()),),
        ).fetchone()
        self.assertIsNotNone(archived)
        self.assertIn('stale-keeper-tag',archived['tags_json'])

    def test_undo_resumes_after_atomic_publish_before_restored_event(self):
        log,moved,errors=self.recovery.execute(self.action(),db=self.db,return_details=True)
        self.assertEqual(moved,[self.duplicate])
        import organize
        original=organize.native_move
        def publish_then_raise(src,dst,identity):
            original(src,dst,identity)
            raise OSError('simulated interruption after publish')
        with patch('organize.native_move',side_effect=publish_then_raise):
            with self.assertRaisesRegex(OSError,'after publish'):
                self.recovery.undo(log,db=self.db)
        self.assertTrue(self.duplicate.exists())
        self.assertEqual(self.recovery.undo(log,db=self.db),1)
        self.assertTrue(self.duplicate.exists())

    def test_live_photo_pair_cannot_be_removed_as_single_file(self):
        paired=self.photos/'duplicate.MOV'
        paired.write_bytes(b'motion')
        with self.assertRaises(SafetyError):
            self.recovery.execute(self.action(),db=self.db,return_details=True)

    def test_cancel_stops_at_file_boundary_without_moving_source(self):
        cancel=Event()
        cancel.set()
        log,moved,errors=self.recovery.execute(self.action(),db=self.db,cancel=cancel,return_details=True)
        self.assertEqual(moved,[])
        self.assertTrue(errors)
        self.assertTrue(self.duplicate.exists())
        self.assertTrue(self.keeper.exists())


if __name__=='__main__':
    unittest.main()
