import ast
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from folder_sync import FolderSyncManager
from safe_file_engine import SafeFileEngine, RaceConditionError, VerificationError


class SyncHotfixTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.a, self.b = self.root/'a', self.root/'b'
        self.a.mkdir(); self.b.mkdir()
        self.engine = SafeFileEngine(self.root/'state')
        self.manager = FolderSyncManager(self.a, self.b, self.engine)

    def test_two_way_progress_conflict_and_originals(self):
        (self.a/'left.jpg').write_bytes(b'left')
        (self.b/'right.jpg').write_bytes(b'right')
        (self.a/'conflict.jpg').write_bytes(b'left conflict')
        (self.b/'conflict.jpg').write_bytes(b'right conflict')
        events = []
        rows = self.manager.preview_supplement(progress=lambda *v: events.append(v))
        self.assertEqual({r[1] for r in rows}, {'TO_RIGHT','TO_LEFT','CONFLICT'})
        self.assertIn(('比對左側資料夾',0,0,None),events)
        self.assertIn(('比對右側資料夾',0,0,None),events)
        batch = self.manager.execute_supplement(rows, progress=lambda *v: events.append(v))
        self.assertEqual(len(batch.actions),2)
        self.assertEqual(events[-1],('安全補充檔案',2,2,None))
        self.assertEqual((self.a/'right.jpg').read_bytes(),b'right')
        self.assertEqual((self.b/'left.jpg').read_bytes(),b'left')
        self.assertEqual((self.a/'conflict.jpg').read_bytes(),b'left conflict')
        self.assertEqual((self.b/'conflict.jpg').read_bytes(),b'right conflict')

    def test_cancel_during_scan_no_publication(self):
        (self.a/'a.jpg').write_bytes(b'a')
        cancel = threading.Event()
        def progress(phase,n,total,path):
            if n: cancel.set()
        with self.assertRaises(VerificationError):
            self.manager.preview_supplement(cancel=cancel,progress=progress)
        self.assertFalse(list(self.b.iterdir()))
        self.assertFalse(self.manager.state_file.exists())

    def test_cancel_before_execution(self):
        (self.a/'a.jpg').write_bytes(b'a')
        rows = self.manager.preview_supplement()
        cancel = threading.Event(); cancel.set()
        with self.assertRaises(VerificationError):
            self.manager.execute_supplement(rows,cancel=cancel)
        self.assertFalse(list(self.b.iterdir()))

    def test_cancel_between_files_preserves_journal(self):
        for name in ('a.jpg','b.jpg'):
            (self.a/name).write_bytes(name.encode())
        rows = self.manager.preview_supplement()
        cancel = threading.Event()
        def progress(phase,n,total,path):
            if phase=='安全補充檔案' and n==1: cancel.set()
        with self.assertRaises(VerificationError):
            self.manager.execute_supplement(rows,cancel=cancel,progress=progress)
        self.assertEqual((self.b/'a.jpg').read_bytes(),b'a.jpg')
        self.assertFalse((self.b/'b.jpg').exists())
        state = json.loads(self.manager.state_file.read_text(encoding='utf-8'))
        self.assertEqual(len(next(iter(state.values()))['actions']),1)
        self.assertEqual(len(self.manager.execute_supplement(self.manager.preview_supplement()).actions),1)

    def test_replaced_root_rejected_even_with_identical_contents(self):
        (self.a/'a.jpg').write_bytes(b'a')
        rows=self.manager.preview_supplement()
        self.b.rename(self.root/'old-b'); self.b.mkdir()
        with self.assertRaises(RaceConditionError):
            self.manager.execute_supplement(rows)
        self.assertFalse(list(self.b.iterdir()))

    def test_root_replaced_during_transfer(self):
        (self.a/'a.jpg').write_bytes(b'a')
        rows=self.manager.preview_supplement()
        def progress(phase,n,total,path):
            if phase=='安全補充檔案':
                self.b.rename(self.root/'old-b'); self.b.mkdir()
        with self.assertRaises(RaceConditionError):
            self.manager.execute_supplement(rows,progress=progress)
        self.assertFalse(list(self.b.iterdir()))

    def test_unreadable_directory_fails_closed(self):
        def denied(root,onerror):
            onerror(PermissionError('denied'))
            yield root,[],[]
        with patch('folder_sync.os.walk',side_effect=denied):
            with self.assertRaises(PermissionError):self.manager.preview_supplement()
        self.assertFalse(self.manager.state_file.exists())

    def test_hash_verification_not_replaced_by_metadata(self):
        (self.a/'x.jpg').write_bytes(b'a');(self.b/'x.jpg').write_bytes(b'b')
        rows=self.manager.preview_supplement()
        self.assertEqual(rows[0][1],'CONFLICT')
        self.assertEqual(len(self.manager.execute_supplement(rows).actions),0)
        self.assertEqual((self.b/'x.jpg').read_bytes(),b'b')

    def test_ui_contract(self):
        tree=ast.parse(Path(__file__).with_name('main.py').read_text(encoding='utf-8'))
        fn=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=='sync')
        attrs=[n.attr for n in ast.walk(fn) if isinstance(n,ast.Attribute)]
        self.assertIn('DontUseNativeDialog',attrs)
        self.assertEqual(attrs.count('_rename_work'),2)
        self.assertIn('preview_supplement',attrs)
        self.assertIn('execute_supplement',attrs)
        self.assertNotIn('begin',attrs)

if __name__=='__main__':unittest.main()
