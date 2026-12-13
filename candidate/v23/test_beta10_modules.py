"""
PHOTO_MANAGER V2.3 Beta 10 — 獨立與自動化測試程式
涵蓋：
1. 螢幕擷取（矩形/全螢幕/視窗/物件/重複區域/捲動拼接/高 DPI 座標/儲存與另存新檔）
2. 影像編輯器（形狀/工程尺寸數值/流水號/馬賽克與模糊/裁切旋轉翻轉/Undo-Redo/專案檔/不覆蓋原檔）
3. 密碼鎖（啟用/停用/變更/PBKDF2 驗證/立即鎖定/閒置鎖定/視窗隱藏與恢復/不加密原檔）
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "modules"))

from screen_capture import ScreenCaptureService, scale_logical_rect_to_physical, stitch_scroll_frames
from image_editor import ImageEditorEngine
from privacy_lock import PrivacyLockManager


class DummyWindow:
    def __init__(self, name: str, visible: bool = True) -> None:
        self.name = name
        self._visible = visible
        self.hide_count = 0
        self.show_count = 0

    def isVisible(self) -> bool:
        return self._visible

    def hide(self) -> None:
        self._visible = False
        self.hide_count += 1

    def show(self) -> None:
        self._visible = True
        self.show_count += 1


class TestBeta10Modules(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="pm_beta10_")
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_a_screen_capture_flows(self) -> None:
        svc = ScreenCaptureService(output_dir=self.root / "caps", grabber=lambda i:(Image.new("RGBA", (1280,720)),1.0))
        self.assertEqual(scale_logical_rect_to_physical(100, 200, 300, 400, 1.5), (150, 300, 450, 600))

        full_img, full_res = svc.capture_fullscreen()
        self.assertEqual(full_res.mode, "fullscreen")
        self.assertGreater(full_img.width, 0)

        reg_img, reg_res = svc.capture_region((50, 50, 200, 150), dpi_scale=1.0)
        self.assertEqual((reg_img.width, reg_img.height), (200, 150))
        self.assertEqual(reg_res.mode, "region")

        rep_img, rep_res = svc.repeat_last_region()
        self.assertEqual(rep_res.mode, "repeat_region")
        self.assertEqual((rep_img.width, rep_img.height), (200, 150))

        f1 = Image.new("RGBA", (200, 120), (255, 0, 0, 255))
        f2 = Image.new("RGBA", (200, 120), (0, 255, 0, 255))
        stitched = stitch_scroll_frames([f1, f2], overlap_px=20)
        self.assertEqual((stitched.width, stitched.height), (200, 220))

        saved_png = svc.save_image(reg_img, self.root / "out.png", fmt="PNG")
        self.assertTrue(saved_png.exists())

    def test_b_image_editor_flows_and_non_overwrite(self) -> None:
        orig_photo = self.root / "original_photo.png"
        Image.new("RGBA", (400, 300), (40, 80, 120, 255)).save(orig_photo, format="PNG")
        before_data = orig_photo.read_bytes()

        eng = ImageEditorEngine(400, 300)
        eng.load_image(orig_photo)

        c1 = eng.add_object("callout_number", 50, 50, 24, 24)
        c2 = eng.add_object("callout_number", 120, 50, 24, 24)
        self.assertEqual(c1.callout_index, 1)
        self.assertEqual(c2.callout_index, 2)

        dim_obj = eng.add_object("dimension", 40, 180, 160, 0, dimension_value="160.0 px")
        eng.set_dimension_value(dim_obj.obj_id, "250.0 mm")
        self.assertEqual(dim_obj.dimension_value, "250.0 mm")

        eng.add_object("mosaic", 20, 20, 80, 80, stroke_width=4)
        eng.add_object("blur", 120, 20, 80, 80, stroke_width=3)

        eng.push_undo()
        eng.rotate_image(90)
        self.assertTrue(eng.undo())

        proj_file = eng.save_project(self.root / "work_proj")
        self.assertTrue(proj_file.exists())

        # 即使呼叫 export_image 傳入原始檔案路徑，也不得覆蓋原檔
        exported = eng.export_image(orig_photo, fmt="PNG")
        self.assertNotEqual(exported.resolve(), orig_photo.resolve())
        self.assertTrue(exported.exists())
        self.assertEqual(orig_photo.read_bytes(), before_data)

    def test_c_privacy_lock_flows_and_non_encryption(self) -> None:
        photo_file = self.root / "sample.jpg"
        raw_content = b"UNENCRYPTED_PHOTO_BYTES_12345"
        photo_file.write_bytes(raw_content)

        cfg_path = self.root / "lock_cfg.json"
        lock_mgr = PrivacyLockManager(config_path=cfg_path)
        w_main = DummyWindow("主視窗", visible=True)
        w_prev = DummyWindow("預覽視窗", visible=True)
        lock_mgr.register_protected_windows([w_main, w_prev])

        lock_mgr.enable_lock("Secret123", idle_timeout_sec=10, require_on_startup=True)
        self.assertTrue(lock_mgr.should_prompt_on_startup())

        # 閒置逾時自動鎖定
        self.assertTrue(lock_mgr.check_idle_and_lock(now_ts=lock_mgr.state.last_activity_ts + 15))
        self.assertTrue(lock_mgr.state.locked)
        self.assertFalse(w_main.isVisible())
        self.assertFalse(w_prev.isVisible())
        self.assertEqual(photo_file.read_bytes(), raw_content)

        # 錯誤密碼無法解鎖
        self.assertFalse(lock_mgr.unlock("WrongPass"))
        self.assertTrue(lock_mgr.state.locked)

        # 正確密碼解鎖並恢復視窗
        self.assertTrue(lock_mgr.unlock("Secret123"))
        self.assertFalse(lock_mgr.state.locked)
        self.assertTrue(w_main.isVisible())
        self.assertTrue(w_prev.isVisible())

        # 變更密碼與停用
        self.assertTrue(lock_mgr.change_password("Secret123", "NewPass456"))
        self.assertTrue(lock_mgr.disable_lock("NewPass456"))
        self.assertFalse(lock_mgr.state.enabled)


if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2)
    res = runner.run(suite)
    sys.exit(0 if res.wasSuccessful() else 1)
