import unittest
from image_editor import ImageEditorEngine
class SelectionTests(unittest.TestCase):
 def test_topmost_and_hidden(self):
  e=ImageEditorEngine(100,100); a=e.add_object('rect',10,10,30,30); b=e.add_object('rect',15,15,30,30)
  self.assertEqual(e.select_at(20,20),b.obj_id); b.visible=False; self.assertEqual(e.select_at(20,20),a.obj_id); self.assertIsNone(e.select_at(90,90))
 def test_move_undo(self):
  e=ImageEditorEngine(100,100); a=e.add_object('freehand',10,10,20,20,points=[(10,10),(30,30)]); e.move_object(a.obj_id,5,6); self.assertEqual(a.points[0],(15,16)); e.undo(); self.assertEqual(e.objects[0].points[0],(10,10))
 def test_style(self):
  e=ImageEditorEngine(100,100); a=e.add_object('rect',10,10,20,20); e.update_style(a.obj_id,'#123456',7); self.assertEqual(a.stroke_width,7); self.assertEqual(a.color,'#123456'); e.undo(); self.assertEqual(e.objects[0].stroke_width,3)
  with self.assertRaises(ValueError):e.update_style(a.obj_id,'invalid',7)
if __name__=='__main__':unittest.main()
