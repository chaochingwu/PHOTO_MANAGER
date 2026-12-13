import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from image_editor import ImageEditorEngine

class EditorHistoryExportTests(unittest.TestCase):
    def test_annotations_share_base_and_history_bounded(self):
        e=ImageEditorEngine(400,300)
        base=e.base_image
        for i in range(90):e.add_object('rect',1,2,30,20)
        self.assertEqual(len(e._undo_stack),64)
        self.assertTrue(all(row['base_image'] is base for row in e._undo_stack))
        self.assertTrue(e.undo());self.assertEqual(len(e.objects),89)
        self.assertTrue(e.redo());self.assertEqual(len(e.objects),90)
    def test_fill_copy_on_write_and_transform_undo_redo(self):
        e=ImageEditorEngine(40,30)
        old=e.base_image.tobytes()
        e.add_object('rect',2,2,8,8)
        e.flood_fill_canvas(0,0,'#ffffff')
        changed=e.base_image.tobytes()
        self.assertNotEqual(old,changed)
        self.assertTrue(e.undo());self.assertEqual(e.base_image.tobytes(),old)
        self.assertTrue(e.redo());self.assertEqual(e.base_image.tobytes(),changed)
        e.rotate_image(90)
        self.assertTrue(e.undo());self.assertEqual(e.base_image.tobytes(),changed)
    def test_image_history_budget(self):
        e=ImageEditorEngine(40,30);e.HISTORY_IMAGE_BYTES=5000
        for _ in range(10):e.flip_image()
        self.assertEqual(len(e._undo_stack),1)
        self.assertTrue(e.undo())
    def test_original_and_existing_output_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);original=root/'photo.png'
            Image.new('RGB',(20,20),'red').save(original)
            raw=original.read_bytes()
            e=ImageEditorEngine();e.load_image(original)
            saved=e.export_image(original)
            self.assertEqual(saved,root/'photo_edited.png')
            first=saved.read_bytes()
            with self.assertRaises(FileExistsError):e.export_image(original)
            self.assertEqual(original.read_bytes(),raw)
            self.assertEqual(saved.read_bytes(),first)
            self.assertFalse(list(root.glob('.prismora_editor_*')))
    def test_late_collision_preserves_external_output(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);out=root/'target.png'
            e=ImageEditorEngine(20,20)
            from organize import native_move
            def race(src,dest,identity):
                dest.write_bytes(b'external')
                return native_move(src,dest,identity)
            with patch('organize.native_move',side_effect=race):
                with self.assertRaises(Exception):e.export_image(out)
            self.assertEqual(out.read_bytes(),b'external')
            self.assertFalse(list(root.glob('.prismora_editor_*')))
    def test_project_load_resets_old_history_and_object_counter(self):
        with tempfile.TemporaryDirectory() as d:
            e=ImageEditorEngine(20,20);e.add_object('rect',1,1,3,3)
            p=e.save_project(Path(d)/'project.json')
            e.add_object('rect',2,2,3,3)
            e.load_project(p)
            self.assertFalse(e.undo())
            self.assertNotEqual(e.add_object('rect',3,3,3,3).obj_id,e.objects[0].obj_id)
