"""DEV regression: modal batch rename must not compete with the modeless viewer.

Exercises the actual Browser.rename_batch method with isolated dialog/worker
doubles. Native Qt stacking and display still require a Windows GUI replay.
"""
import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace, ModuleType
from unittest.mock import patch


def load_rename_method():
    source = Path(__file__).with_name("main.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    browser = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Browser")
    method = next(n for n in browser.body if isinstance(n, ast.FunctionDef) and n.name == "rename_batch")
    namespace = {"QDialog": SimpleNamespace(DialogCode=SimpleNamespace(Accepted=1))}
    exec(compile(ast.Module(body=[method], type_ignores=[]), "main.py", "exec"), namespace)
    return namespace["rename_batch"]


class RenameDialogOrderingTests(unittest.TestCase):
    def run_case(self, *, busy=False, paths=(), accepted=False):
        events = []
        selected = list(paths)
        viewer = {"open": True}
        original_selection = tuple(sorted(paths, key=lambda p: str(p).casefold()))

        def close_viewer():
            events.append("close")
            viewer["open"] = False
            selected.clear()  # lifecycle callbacks may alter browser selection

        def dialog(parent, snapshot):
            self.assertFalse(viewer["open"], "preview must close before dialog creation")
            self.assertEqual(tuple(snapshot), original_selection)
            events.append("dialog")
            return SimpleNamespace(
                exec=lambda: 1 if accepted else 0,
                options=lambda: ("*_%N", 1, 3, "", False),
            )

        def start_worker(fn, after, message):
            events.append("worker")
            after(fn())

        def stems_for(snapshot, *args, **kwargs):
            self.assertEqual(tuple(snapshot), original_selection)
            return ["new_" + p.stem for p in snapshot]

        browser = SimpleNamespace(
            busy=busy, selected=lambda: selected, close_viewer=close_viewer,
            error=lambda message: events.append("error"),
            _rename_work=start_worker,
            apply_rename=lambda snapshot, names: events.append(("apply", tuple(snapshot), names)),
        )
        gui = ModuleType("batch_rename_dialog")
        gui.BatchRenameDialog = dialog
        rules = ModuleType("batch_rename_rules")
        rules.stems_for = stems_for
        with patch.dict(sys.modules, {"batch_rename_dialog": gui, "batch_rename_rules": rules}):
            load_rename_method()(browser)
        return events

    def test_preview_closes_before_modal_and_cancel_never_mutates(self):
        self.assertEqual(self.run_case(paths=[Path("z.jpg")]), ["close", "dialog"])

    def test_accepted_uses_sorted_frozen_selection(self):
        a, z = Path("a.jpg"), Path("z.jpg")
        self.assertEqual(self.run_case(paths=[z, a], accepted=True),
                         ["close", "dialog", "worker", ("apply", (a, z), ["new_a", "new_z"])])

    def test_busy_does_not_close_viewer_or_open_dialog(self):
        self.assertEqual(self.run_case(busy=True, paths=[Path("a.jpg")]), ["error"])

    def test_empty_selection_does_not_close_viewer(self):
        self.assertEqual(self.run_case(), ["error"])


if __name__ == "__main__":
    unittest.main()
