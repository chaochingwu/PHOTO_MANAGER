import ctypes
import json
import unittest
from unittest.mock import patch
from dialog_chrome import apply_dark_caption, install_dialog_chrome, require_caption_applied, CAPTION, TEXT


class DialogChromeTests(unittest.TestCase):
    def call(self, build, failures=()):
        calls = []
        def setter(hwnd, attr, data, size):
            calls.append((hwnd, attr, ctypes.cast(data, ctypes.POINTER(ctypes.c_uint32)).contents.value, size))
            return -1 if attr in failures else 0
        return apply_dark_caption(123, build, setter), calls

    def test_windows11_explicit_caption_and_text(self):
        results, calls = self.call(22631)
        self.assertEqual(calls, [(123,20,1,4),(123,35,CAPTION,4),(123,36,TEXT,4)])
        self.assertEqual(results, {20:0,35:0,36:0})

    def test_windows10_no_unsupported_color_attributes(self):
        _, calls = self.call(19045)
        self.assertEqual(calls, [(123,20,1,4)])

    def test_legacy_fallback(self):
        results, calls = self.call(17763,(20,))
        self.assertEqual(calls, [(123,20,1,4),(123,19,1,4)])
        self.assertEqual(results,{20:-1,19:0})

    def test_modern_failure_does_not_skip_explicit_colors(self):
        results, calls = self.call(22000,(20,35))
        self.assertEqual(list(results),[20,35,36])
        self.assertEqual(results[36],0)

    def test_non_windows_no_qt_required(self):
        with patch('dialog_chrome.sys.platform','linux'):
            self.assertIsNone(install_dialog_chrome(None))

    def test_native_setter_status_gate(self):
        record={'hwnd':123,'build':22631,'results':{'20':0,'35':0,'36':0}}
        self.assertEqual(require_caption_applied(json.dumps(record),123),record['results'])
        for changes in ({'hwnd':456},{'build':19045},{'results':{'35':-2147024809,'36':0}},{'results':{'35':0}}):
            with self.assertRaises(AssertionError):
                require_caption_applied(json.dumps(dict(record,**changes)),123)
        with self.assertRaises(AssertionError):
            require_caption_applied(None,123)
