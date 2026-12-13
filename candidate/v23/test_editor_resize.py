import unittest
from image_editor import ImageEditorEngine
class ResizeTests(unittest.TestCase):
 def test_points_and_undo(self):
  e=ImageEditorEngine(100,100); a=e.add_object('freehand',10,20,20,10,points=[(10,20),(30,30)])
  self.assertTrue(e.resize_object(a.obj_id,40,30)); self.assertEqual(a.points,[(10,20),(50,50)])
  e.undo(); self.assertEqual(e.objects[0].points,[(10,20),(30,30)])
 def test_invalid(self):
  e=ImageEditorEngine(100,100); a=e.add_object('rect',0,0,10,10)
  for n in (0,-1,float('nan'),float('inf')):
   with self.assertRaises(ValueError): e.resize_object(a.obj_id,n,10)
  self.assertEqual(a.width,10)
