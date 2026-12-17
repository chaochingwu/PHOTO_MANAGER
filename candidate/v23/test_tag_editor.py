import ast
import tempfile
import unittest
from pathlib import Path

from catalog_db import CatalogDatabase
from catalog_search import split_tags


class TagEditorDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pm_tag_editor_")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = CatalogDatabase(self.root / "catalog.sqlite")
        self.addCleanup(self.db.close)
        self.a = self.root / "a.jpg"
        self.b = self.root / "b.jpg"
        self.a.write_bytes(b"ORIGINAL-A")
        self.b.write_bytes(b"ORIGINAL-B")
        self.db.batch_update([self.a], add_tags=["美女", "旅遊"])
        self.db.batch_update([self.b], add_tags=["風景"])

    def test_single_photo_tags_can_be_replaced(self):
        self.db.set_tags(self.a, ["帥哥", "我兒子"])
        self.assertEqual(self.db.get_photo(self.a)["tags"], ["帥哥", "我兒子"])

    def test_batch_replace_is_atomic_and_replaces_old_tags(self):
        count = self.db.batch_set_tags([self.a, self.b], ["家庭", "週末"])
        self.assertEqual(count, 2)
        self.assertEqual(self.db.get_photo(self.a)["tags"], ["家庭", "週末"])
        self.assertEqual(self.db.get_photo(self.b)["tags"], ["家庭", "週末"])

    def test_empty_list_clears_tags(self):
        self.db.set_tags(self.a, [])
        self.assertEqual(self.db.get_photo(self.a)["tags"], [])

    def test_invalid_batch_replace_keeps_all_previous_tags(self):
        before_a = self.db.get_photo(self.a)["tags"]
        before_b = self.db.get_photo(self.b)["tags"]
        with self.assertRaises(Exception):
            self.db.batch_set_tags([self.a, self.b], ["有效", "   "])
        self.assertEqual(self.db.get_photo(self.a)["tags"], before_a)
        self.assertEqual(self.db.get_photo(self.b)["tags"], before_b)

    def test_get_tags_for_paths_returns_each_photo_separately(self):
        values = self.db.get_tags_for_paths([self.a, self.b])
        self.assertEqual(values[str(self.a.resolve())], ["旅遊", "美女"])
        self.assertEqual(values[str(self.b.resolve())], ["風景"])

    def test_tags_parse_comma_examples_and_deduplicate(self):
        self.assertEqual(split_tags("帥哥,我兒子,帥哥，家庭、旅遊"), ["帥哥", "我兒子", "家庭", "旅遊"])

    def test_photo_bytes_are_never_modified_by_tag_edit(self):
        self.db.batch_set_tags([self.a, self.b], ["家庭"])
        self.assertEqual(self.a.read_bytes(), b"ORIGINAL-A")
        self.assertEqual(self.b.read_bytes(), b"ORIGINAL-B")

    def test_large_selection_tag_read_is_chunked(self):
        paths = []
        for i in range(1205):
            p = self.root / f"batch_{i:04d}.jpg"
            p.write_bytes(b"x")
            paths.append(p)
        self.db.batch_update(paths, add_tags=["大批次"])
        found = self.db.get_tags_for_paths(paths)
        self.assertEqual(len(found), 1205)
        self.assertTrue(all(found[str(p.resolve())] == ["大批次"] for p in paths))


class TagEditorSourceContractTests(unittest.TestCase):
    def test_menu_uses_edit_label_and_dialog(self):
        source = Path(__file__).with_name("main.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        browser = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Browser")
        methods = {n.name: n for n in browser.body if isinstance(n, ast.FunctionDef)}
        tag_method = ast.get_source_segment(source, methods["tag"])
        self.assertIn("TagEditorDialog", tag_method)
        self.assertIn("batch_set_tags", tag_method)
        self.assertIn("batch_update", tag_method)
        self.assertIn("編輯 TAG…", source)
        self.assertNotIn("加入 TAG", source)

    def test_dialog_has_explicit_append_replace_and_hint(self):
        source = Path(__file__).with_name("tag_editor_dialog.py").read_text(encoding="utf-8")
        self.assertIn("追加 TAG（保留每張照片原有標籤）", source)
        self.assertIn("取代全部 TAG", source)
        self.assertIn("帥哥,我兒子", source)
        self.assertIn("半形逗號", source)


if __name__ == "__main__":
    unittest.main()
