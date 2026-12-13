import unittest
from image_editor import ImageEditorEngine

class TransformTests(unittest.TestCase):
    def test_crop_translates_points_and_undo(self):
        e=ImageEditorEngine(100,80);a=e.add_object('freehand',10,20,20,10,points=[(10,20),(30,30)])
        e.crop_image(5,10,90,70);self.assertEqual(a.points,[(5,10),(25,20)]);self.assertEqual(e.base_image.size,(85,60));e.render_image()
        self.assertTrue(e.undo());self.assertEqual(e.objects[0].points,[(10,20),(30,30)])
        self.assertTrue(e.redo());self.assertEqual(e.objects[0].points,[(5,10),(25,20)])
    def test_rotate_rect_and_arrow_endpoints(self):
        e=ImageEditorEngine(100,80);r=e.add_object('rect',10,20,30,15);a=e.add_object('arrow',10,20,30,15)
        e.rotate_image(90);self.assertEqual(e.base_image.size,(80,100));self.assertEqual((r.x,r.y,r.width,r.height),(44,10,15,30));self.assertEqual((a.x,a.y,a.width,a.height),(59,10,-15,30));e.render_image()
        e.rotate_image(-90);self.assertEqual((a.x,a.y,a.width,a.height),(10,20,30,15));self.assertEqual((r.x,r.y,r.width,r.height),(10,20,30,15))
    def test_flip_and_scale_points(self):
        e=ImageEditorEngine(100,80);a=e.add_object('freehand',10,20,20,10,points=[(10,20),(30,30)])
        e.flip_image();self.assertEqual(a.points,[(89,20),(69,30)]);e.resize_image_and_canvas(200,160);self.assertEqual(a.points,[(178,40),(138,60)]);e.render_image()
    def test_invalid_preserves_state(self):
        e=ImageEditorEngine(100,80);e.add_object('rect',10,20,30,15);n=len(e._undo_stack)
        for fn,args in [(e.rotate_image,(45,)),(e.crop_image,(-1,0,20,20))]:
            with self.assertRaises(ValueError):fn(*args)
        self.assertEqual(len(e._undo_stack),n);self.assertEqual(e.base_image.size,(100,80))
    def test_labels_stay_editable(self):
        e=ImageEditorEngine(100,80);a=e.add_object('text',10,20,15,8,text='hello');e.rotate_image(90)
        self.assertEqual((a.x,a.y,a.text),(59,10,'hello'));e.render_image();self.assertTrue(e.undo());self.assertEqual(e.objects[0].text,'hello')
