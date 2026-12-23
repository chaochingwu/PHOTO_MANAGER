"""Dedup reader barrier regression; synthetic files only, no native recycle."""
import ast
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock
from auto_dedup import plan_duplicates, recycle_after_readers, recycle_with_display_aliases


class DedupReaderBarrier(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name).resolve()
        self.a, self.b = root/'a.jpg', root/'b.jpg'
        self.a.write_bytes(b'synthetic'); self.b.write_bytes(b'synthetic')
        self.plan = plan_duplicates([self.a, self.b], root)

    def test_timeout_never_recycles(self):
        trash = Mock(); wait = Mock(return_value=False)
        with self.assertRaisesRegex(OSError, '未移除任何檔案'):
            recycle_after_readers(self.plan, trash, wait)
        wait.assert_called_once_with(15000); trash.assert_not_called()
        self.assertTrue(self.a.exists() and self.b.exists())

    def test_wait_before_recycle(self):
        calls = []
        def wait(ms):
            self.assertEqual(ms, 15000); calls.append('idle'); return True
        def recycle(path):
            self.assertEqual(calls, ['idle']); calls.append('recycle')
            Path(path).rename(Path(path).with_suffix('.recycled'))
        moved, errors = recycle_after_readers(self.plan, recycle, wait)
        self.assertEqual((moved, errors), ([self.b], []))
        self.assertEqual(calls, ['idle', 'recycle'])
        self.assertEqual(self.a.read_bytes(), b'synthetic')

    def test_cancel_before_wait(self):
        cancel = Event(); cancel.set(); wait = Mock(); trash = Mock()
        moved, errors = recycle_after_readers(self.plan, trash, wait, cancel=cancel)
        self.assertFalse(moved); self.assertEqual(len(errors), 1)
        wait.assert_not_called(); trash.assert_not_called()
        self.assertTrue(self.b.exists())

    def test_cancel_during_wait(self):
        cancel = Event(); trash = Mock()
        def wait(ms):cancel.set();return True
        moved, errors = recycle_after_readers(self.plan, trash, wait, cancel=cancel)
        self.assertFalse(moved); self.assertEqual(len(errors), 1)
        trash.assert_not_called(); self.assertTrue(self.b.exists())

    def test_native_failure_preserves_candidate(self):
        trash = Mock(side_effect=PermissionError('synthetic access denied'))
        moved, errors = recycle_after_readers(self.plan, trash, lambda _:True)
        self.assertFalse(moved); self.assertIn('access denied',errors[0][1]); self.assertTrue(self.b.exists())

    def test_display_aliases_only_successful_recycle_and_before_mutation(self):
        import os
        from unittest.mock import patch
        from catalog_search import path_key
        alias = self.b.parent/'SHORT~1'/self.b.name
        other = self.a.parent/'other'/self.b.name
        key = path_key(self.b)
        def resolve(p, **kwargs):
            self.assertTrue(self.b.exists(), 'resolved after recycling')
            return key if p == alias else path_key(p, **kwargs)
        def trash(p):
            Path(p).rename(Path(p).with_suffix('.recycled'))
        with patch('catalog_search.path_key', side_effect=resolve):
            moved, errors, removed = recycle_with_display_aliases(self.plan, [self.a, alias, other], recycle_after_readers, trash, lambda _:True)
        self.assertEqual((moved, errors), ([self.b], []))
        self.assertEqual(set(removed), {self.b, alias})
        self.assertTrue(self.a.exists())

    def test_display_aliases_recycle_failure_retains_rows(self):
        alias = self.b.parent/'SHORT~1'/self.b.name
        from unittest.mock import patch
        from catalog_search import path_key
        key = path_key(self.b)
        with patch('catalog_search.path_key', return_value=key):
            moved, errors, removed = recycle_with_display_aliases(self.plan, [alias], recycle_after_readers, Mock(side_effect=PermissionError('locked')), lambda _:True)
        self.assertEqual((moved, removed), ([], []))
        self.assertEqual(len(errors), 1)
        self.assertTrue(self.b.exists())

    def test_collision_retry_revalidates_and_succeeds(self):
        calls=[]
        def trash(path):
            calls.append(path)
            if len(calls)==1:raise FileExistsError('The file exists.')
            Path(path).rename(Path(path).with_suffix('.recycled'))
        moved, errors=recycle_after_readers(self.plan,trash,lambda _:True)
        self.assertEqual((moved,errors),([self.b],[]))
        self.assertEqual(len(calls),2)
        self.assertEqual(self.a.read_bytes(),b'synthetic')

    def test_collision_changed_candidate_never_retries(self):
        def trash(path):
            Path(path).write_bytes(b'changed')
            raise FileExistsError('The file exists.')
        action=Mock(side_effect=trash)
        moved,errors=recycle_after_readers(self.plan,action,lambda _:True)
        self.assertFalse(moved)
        self.assertEqual(len(errors),1)
        action.assert_called_once()
        self.assertEqual(self.b.read_bytes(),b'changed')

    def test_collision_persistent_failure_stops_after_two_calls(self):
        action=Mock(side_effect=FileExistsError('The file exists.'))
        moved,errors=recycle_after_readers(self.plan,action,lambda _:True)
        self.assertFalse(moved)
        self.assertEqual(len(errors),1)
        self.assertEqual(action.call_count,2)
        self.assertTrue(self.a.exists() and self.b.exists())

    def test_ui_contract(self):
        tree=ast.parse(Path(__file__).with_name('main.py').read_text(encoding='utf-8'))
        browser=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Browser')
        methods={n.name:n for n in browser.body if isinstance(n,ast.FunctionDef)}
        for name in ('_delete_paths','_execute_duplicate_plan'):
            src=ast.unparse(methods[name])
            self.assertLess(src.index('self._quiesce_recycle_readers()'),src.index('self._rename_work('))
        src=ast.unparse(methods['_quiesce_recycle_readers'])
        for token in ('self.media_epoch += 1','self.media_pool.clear()','self.video_thumb.cancel()','self.selection_epoch += 1'):
            self.assertIn(token,src)
        dedup=ast.unparse(methods['find_duplicates'])
        self.assertIn('media_scope(visible, self.selected())',dedup)
        self.assertNotIn('list(self.paths)',dedup)
        self.assertIn('self.detail_proxy.rowCount()',dedup)
        self.assertIn('self.gallery.count()',dedup)
        self.assertNotIn('plan[:1000]',dedup)
        self.assertIn('paged=True',dedup)
        self.assertIn('QMessageBox.question',dedup)
        self.assertLess(dedup.index('self.preview('),dedup.index('self._execute_duplicate_plan(plan,'))
        self.assertIn('self._execute_duplicate_plan(plan,',dedup)
