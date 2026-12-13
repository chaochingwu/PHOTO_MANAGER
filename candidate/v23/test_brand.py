import unittest
from pathlib import Path
from PIL import Image
from build_info import PRODUCT_NAME, VERSION

class TestBrand(unittest.TestCase):
    def test_beta_and_name(self):
        self.assertEqual(PRODUCT_NAME,'PRISMORA')
        self.assertIn('Beta',VERSION)
    def test_icon_sizes_and_alpha(self):
        p=Path(__file__).parent/'assets'
        with Image.open(p/'app.ico') as im:
            self.assertTrue({(16,16),(32,32),(48,48),(256,256)} <= im.ico.sizes())
        for name in ['app.png','prismora_dark.png','prismora_light.png']:
            with Image.open(p/name) as im:
                self.assertEqual(im.mode,'RGBA')
                self.assertEqual(im.getchannel('A').getextrema(),(0,255))
    def test_original_data_identity_retained(self):
        src=Path(__file__).with_name('main.py').read_text(encoding='utf-8')
        self.assertIn("/'PHOTO_MANAGER_V23'",src)
        self.assertIn("app.setApplicationName('PHOTO_MANAGER_V23')",src)
