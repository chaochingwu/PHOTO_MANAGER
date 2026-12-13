import unittest,tempfile,json
from pathlib import Path
from PIL import Image
from image_editor import ImageEditorEngine
class Dev31Tests(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);original=root/'original.png'
            Image.new('RGBA',(40,30),'red').save(original);raw=original.read_bytes()
            e=ImageEditorEngine();e.load_image(original);e.flood_fill_canvas(0,0,'#ffffff');e.rotate_image(90);e.flip_image();e.crop_image(0,0,20,25);e.add_object('rect',1,1,5,5)
            expected=e.base_image.tobytes();rendered=e.render_image().tobytes();p=e.save_project(root/'project.json')
            self.assertEqual(original.read_bytes(),raw);original.unlink()
            f=ImageEditorEngine();f.load_project(p)
            self.assertEqual(f.base_image.tobytes(),expected);self.assertEqual(f.render_image().tobytes(),rendered)
            f.add_object('rect',2,2,4,4);self.assertEqual(len({o.obj_id for o in f.objects}),len(f.objects))
            bad=json.loads(p.read_text());bad['base_image_png']='invalid!';bp=root/'bad.json';bp.write_text(json.dumps(bad));before=f.base_image.tobytes();ids=[o.obj_id for o in f.objects]
            with self.assertRaises(Exception):f.load_project(bp)
            self.assertEqual(f.base_image.tobytes(),before);self.assertEqual([o.obj_id for o in f.objects],ids)
            legacy=root/'legacy.json';legacy.write_text(json.dumps({'canvas_size':[5,6],'objects':[]}));f.load_project(legacy)
            self.assertIsNone(f.source_path);self.assertEqual(f.base_image.size,(5,6));self.assertFalse(f._undo_stack or f._redo_stack)
