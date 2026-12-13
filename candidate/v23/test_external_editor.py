import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from external_editor import EditorRegistry, copy_for_editor, launch_copy
from safe_file_engine import SafeFileEngine, SafetyError

class ExternalEditorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.program=self.root/'test editor.exe';self.program.write_bytes(b'fixture only, not executable')
        self.src=self.root/'original.jpg';self.src.write_bytes(b'original')
        self.dest=self.root/'edit copy.jpg';self.engine=SafeFileEngine(self.root/'operations')
    def test_registry_add_remove_without_touching_program(self):
        r=EditorRegistry(self.root/'editors.json');r.add('HyperSnap',self.program)
        self.assertEqual(r.read(),{'HyperSnap':str(self.program)})
        with self.assertRaises(ValueError):r.add('hypersnap',self.program)
        r.remove('HyperSnap');self.assertEqual(r.read(),{});self.assertTrue(self.program.exists())
    def test_copy_and_launch_only_copy_without_shell(self):
        path=copy_for_editor(self.engine,self.program,self.src,self.dest)
        with patch('external_editor.subprocess.Popen') as popen:
            launch_copy(self.program,path)
            popen.assert_called_once_with([str(self.program),str(path)],cwd=str(self.program.parent),shell=False)
        path.write_bytes(b'edited');self.assertEqual(self.src.read_bytes(),b'original')
    def test_overwrite_same_file_and_extension_blocked(self):
        with self.assertRaises(SafetyError):copy_for_editor(self.engine,self.program,self.src,self.src)
        self.dest.write_bytes(b'keep')
        with self.assertRaises(SafetyError):copy_for_editor(self.engine,self.program,self.src,self.dest)
        self.assertEqual(self.dest.read_bytes(),b'keep')
        with self.assertRaises(ValueError):copy_for_editor(self.engine,self.program,self.src,self.root/'wrong.png')
    def test_missing_program_fails_before_copy(self):
        self.program.unlink()
        with self.assertRaises(ValueError):copy_for_editor(self.engine,self.program,self.src,self.dest)
        self.assertFalse(self.dest.exists())
    def test_launch_failure_preserves_copy(self):
        path=copy_for_editor(self.engine,self.program,self.src,self.dest)
        with patch('external_editor.subprocess.Popen',side_effect=OSError('simulated failure')):
            with self.assertRaises(OSError):launch_copy(self.program,path)
        self.assertEqual(path.read_bytes(),b'original');self.assertEqual(self.src.read_bytes(),b'original')
