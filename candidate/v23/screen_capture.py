"""
PHOTO_MANAGER V2.3 Beta 10 — 螢幕擷取模組 (screen_capture.py)
參考 HyperSnap 8 操作設計，採獨立模組架構（不修改既有 main.py）。

功能支援：
- 矩形區域擷取
- 指定視窗矩形擷取（需由呼叫端提供實際視窗區域；尚無 Win32 選取介面）
- 全螢幕擷取
- 物件矩形擷取（需由呼叫端提供實際區域）
- 多螢幕支援
- 延遲擷取（支援倒數秒數）
- 重複上次擷取區域
- 多段影格拼接工具（尚無自動捲動視窗操作）
- 高 DPI 座標處理（邏輯座標與實體像素縮放換算）
- 複製至剪貼簿
- 儲存及另存新檔
- 擷取後直接進入影像編輯器（透過回呼/訊號銜接 image_editor）
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image

try:
    from PySide6.QtCore import QBuffer, QIODevice, Qt, Signal
    from PySide6.QtGui import QGuiApplication, QImage, QPixmap
    from PySide6.QtWidgets import (
        QApplication,
        QCheckBox,
        QComboBox,
        QFileDialog,
        QHBoxLayout,
        QLabel,
        QMainWindow,
        QMessageBox,
        QPushButton,
        QSpinBox,
        QVBoxLayout,
        QWidget,
    )
    HAS_PYSIDE6 = True
except ImportError:
    HAS_PYSIDE6 = False


DEFAULT_FONT_FAMILY = "Noto Sans TC"
DARK_THEME_QSS = """
QWidget {
    background-color: #1E1F22;
    color: #E6E8EC;
    font-family: "Noto Sans TC", "Microsoft JhengHei", sans-serif;
    font-size: 13px;
}
QMainWindow, QFrame#Panel {
    background-color: #26282C;
    border: 1px solid #3A3D44;
    border-radius: 6px;
}
QPushButton {
    background-color: #32353B;
    color: #F0F2F5;
    border: 1px solid #474B54;
    border-radius: 5px;
    padding: 6px 12px;
}
QPushButton:hover {
    background-color: #3E424A;
    border-color: #5C6270;
}
QPushButton:pressed {
    background-color: #2B6CB0;
}
QComboBox, QSpinBox {
    background-color: #1B1C1F;
    color: #E6E8EC;
    border: 1px solid #474B54;
    border-radius: 4px;
    padding: 4px 8px;
}
QLabel#StatusLabel {
    color: #A0A8B4;
    font-size: 12px;
}
"""


@dataclass
class CaptureResult:
    mode: str
    image_path: Optional[str]
    width: int
    height: int
    dpi_scale: float
    screen_index: int
    rect_logical: Tuple[int, int, int, int]
    captured_at: str
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def scale_logical_rect_to_physical(
    x: int, y: int, width: int, height: int, dpi_scale: float
) -> Tuple[int, int, int, int]:
    """將高 DPI 邏輯座標轉換為實體像素座標（確保寬高至少為 1）。"""
    if dpi_scale <= 0:
        raise ValueError("dpi_scale 必須大於 0")
    px = max(0, int(round(x * dpi_scale)))
    py = max(0, int(round(y * dpi_scale)))
    pw = max(1, int(round(width * dpi_scale)))
    ph = max(1, int(round(height * dpi_scale)))
    return (px, py, pw, ph)


def stitch_scroll_frames(
    frames: List[Image.Image], overlap_px: int = 40
) -> Image.Image:
    """
    將捲動視窗擷取的多張影格依重疊高度垂直拼接。
    若僅有一張影格則直接回傳複本。
    """
    if not frames:
        raise ValueError("frames 不可為空")
    if len(frames) == 1:
        return frames[0].copy()
    if overlap_px < 0:
        raise ValueError("overlap_px 不可為負數")

    base_w = min(im.width for im in frames)
    safe_overlap = min(overlap_px, max(0, min(im.height for im in frames) - 1))
    effective_heights = [frames[0].height] + [
        max(1, im.height - safe_overlap) for im in frames[1:]
    ]
    total_h = sum(effective_heights)

    canvas = Image.new("RGBA", (base_w, total_h), (30, 31, 34, 255))
    cursor_y = 0
    for idx, im in enumerate(frames):
        rgba = im.convert("RGBA")
        if rgba.width != base_w:
            rgba = rgba.crop((0, 0, base_w, rgba.height))
        if idx == 0:
            canvas.paste(rgba, (0, cursor_y))
            cursor_y += rgba.height
        else:
            cropped = rgba.crop((0, safe_overlap, base_w, rgba.height))
            canvas.paste(cropped, (0, cursor_y))
            cursor_y += cropped.height
    return canvas


class ScrollFrames:
    """Bounded vertical stitching: only append a uniquely verified pixel overlap."""
    def __init__(self, *, max_frames=25, max_pixels=40_000_000, min_overlap=16):
        self.max_frames=max_frames; self.max_pixels=max_pixels; self.min_overlap=min_overlap
        self.parts=[]; self.previous=None; self.height=0; self.count=0

    def append(self, image):
        im=image.convert('RGBA')
        w,h=im.size
        if self.count>=self.max_frames or w*h>self.max_pixels:
            raise RuntimeError('已達長圖擷取安全上限')
        if self.previous is None:
            self.parts.append(im); self.previous=im; self.height=h; self.count=1
            return True
        if im.size!=self.previous.size:raise RuntimeError('擷取尺寸改變，已停止')
        # Compare exact row bytes; prefix-function gives all matching suffix lengths
        # in linear time. No guessed overlap, approximate or silent missing rows.
        from hashlib import blake2b
        def rows(img):
            data=img.tobytes();stride=w*4
            return [blake2b(data[i:i+stride],digest_size=16).digest() for i in range(0,len(data),stride)]
        new,old=rows(im),rows(self.previous)
        if new==old and im.tobytes()==self.previous.tobytes():return False
        seq=new+[None]+old;pi=[0]*len(seq)
        for i in range(1,len(seq)):
            j=pi[i-1]
            while j and seq[i]!=seq[j]:j=pi[j-1]
            if seq[i]==seq[j]:j+=1
            pi[i]=j
        overlaps=[];n=pi[-1]
        while n>=self.min_overlap:
            if n<h and self.previous.crop((0,h-n,w,h)).tobytes()==im.crop((0,0,w,n)).tobytes():overlaps.append(n)
            n=pi[n-1]
            if len(overlaps)>1:break
        if len(overlaps)!=1:raise RuntimeError('無法唯一確認畫面重疊（固定標頭、動畫或重複圖樣），已停止')
        n=overlaps[0];added=h-n
        if w*(self.height+added)>self.max_pixels:raise RuntimeError('已達長圖像素安全上限')
        self.parts.append(im.crop((0,n,w,h)));self.previous=im;self.height+=added;self.count+=1
        return True

    def image(self):
        return stitch_scroll_frames(self.parts,overlap_px=0)


def pil_to_qimage(pil_img: Image.Image) -> "QImage":
    if not HAS_PYSIDE6:
        raise RuntimeError("需要 PySide6 才能轉換 QImage")
    rgba = pil_img.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    return qimg.copy()


def pixmap_to_pil(pix):
    """One real Qt screenshot conversion path; never return a synthetic image."""
    if pix.isNull(): raise RuntimeError('螢幕擷取失敗')
    from io import BytesIO
    buf=QBuffer();buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if not pix.save(buf,'PNG'): raise RuntimeError('無法轉換擷取影像')
    with Image.open(BytesIO(bytes(buf.data()))) as im:return im.convert('RGBA')


class ScreenCaptureService:
    """
    獨立螢幕擷取核心服務（可由 UI 呼叫；測試需明確注入 grabber，不產生假擷取畫面）。
    """

    def __init__(
        self,
        output_dir: Optional[Path] = None,
        on_open_editor: Optional[Callable[[Image.Image, CaptureResult], None]] = None,
        *, grabber=None,
    ) -> None:
        self.output_dir = Path(output_dir or (Path.home() / "Pictures" / "PHOTO_MANAGER_Captures"))
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.on_open_editor = on_open_editor
        self._grabber = grabber
        self.last_region_logical: Optional[Tuple[int, int, int, int]] = None
        self.last_screen_index: int = 0
        self.last_region_screen_index: int = 0
        self.last_capture: Optional[CaptureResult] = None
        self._last_pil_image: Optional[Image.Image] = None

    def list_screens_info(self) -> List[Dict[str, Any]]:
        """列舉可用螢幕資訊（含多螢幕幾何與 DPR）。"""
        if not HAS_PYSIDE6:
            return []
        app = QGuiApplication.instance()
        if app is None:
            return []
        screens = app.screens()
        out: List[Dict[str, Any]] = []
        for idx, sc in enumerate(screens):
            geo = sc.geometry()
            out.append(
                {
                    "index": idx,
                    "name": sc.name(),
                    "x": geo.x(),
                    "y": geo.y(),
                    "width": geo.width(),
                    "height": geo.height(),
                    "dpr": float(sc.devicePixelRatio()),
                }
            )
        return out

    def _grab_virtual_desktop_pil(self, screen_index=0) -> Tuple[Image.Image, float]:
        if self._grabber is not None: return self._grabber(screen_index)
        if not HAS_PYSIDE6 or QGuiApplication.instance() is None:
            raise RuntimeError('找不到可擷取的螢幕')
        screens=QGuiApplication.screens()
        if not 0<=screen_index<len(screens): raise ValueError('選取的螢幕不存在')
        screen=screens[screen_index]
        return pixmap_to_pil(screen.grabWindow(0)),float(screen.devicePixelRatio() or 1.0)

    def capture_fullscreen(self, screen_index: int = 0, delay_sec: float = 0.0) -> Tuple[Image.Image, CaptureResult]:
        if delay_sec > 0:
            time.sleep(min(delay_sec, 10.0))
        full_img, dpr = self._grab_virtual_desktop_pil(screen_index)
        res = CaptureResult(
            mode="fullscreen",
            image_path=None,
            width=full_img.width,
            height=full_img.height,
            dpi_scale=dpr,
            screen_index=screen_index,
            rect_logical=(0, 0, full_img.width, full_img.height),
            captured_at=datetime.now().isoformat(timespec="seconds"),
            notes="全螢幕擷取完成",
        )
        self.last_screen_index = screen_index
        self.last_capture = res
        self._last_pil_image = full_img.copy()
        return full_img, res

    def capture_region(
        self,
        rect_logical: Tuple[int, int, int, int],
        screen_index: int = 0,
        dpi_scale: float = 0.0,
        delay_sec: float = 0.0,
        mode_label: str = "region",
    ) -> Tuple[Image.Image, CaptureResult]:
        if delay_sec > 0:
            time.sleep(min(delay_sec, 10.0))
        x, y, w, h = rect_logical
        if w <= 0 or h <= 0:
            raise ValueError("擷取區域寬與高必須大於 0")

        full_img, detected_dpr = self._grab_virtual_desktop_pil(screen_index)
        eff_dpr = dpi_scale if dpi_scale > 0 else detected_dpr
        px, py, pw, ph = scale_logical_rect_to_physical(x, y, w, h, eff_dpr)

        # Region coordinates are relative to the selected screen. Reject an
        # invalid rectangle, rather than silently returning unrelated pixels.
        if x < 0 or y < 0 or px + pw > full_img.width or py + ph > full_img.height:
            raise ValueError("擷取區域超出選取的螢幕")
        left, top = px, py
        cropped = full_img.crop((left, top, px + pw, py + ph)).convert("RGBA")
        self.last_region_logical = (x, y, w, h)
        self.last_region_screen_index = screen_index
        self.last_screen_index = screen_index

        res = CaptureResult(
            mode=mode_label,
            image_path=None,
            width=cropped.width,
            height=cropped.height,
            dpi_scale=eff_dpr,
            screen_index=screen_index,
            rect_logical=(x, y, w, h),
            captured_at=datetime.now().isoformat(timespec="seconds"),
            notes=f"實體像素區域: ({left}, {top}, {cropped.width}, {cropped.height})",
        )
        self.last_capture = res
        self._last_pil_image = cropped.copy()
        return cropped, res

    def repeat_last_region(self, delay_sec: float = 0.0) -> Tuple[Image.Image, CaptureResult]:
        """重複上次擷取區域。"""
        if self.last_region_logical is None:
            raise RuntimeError("尚未記錄前次擷取區域，無法重複擷取")
        return self.capture_region(
            rect_logical=self.last_region_logical,
            screen_index=self.last_region_screen_index,
            dpi_scale=0.0,
            delay_sec=delay_sec,
            mode_label="repeat_region",
        )

    def capture_window(
        self,
        window_rect: Tuple[int, int, int, int],
        window_title: str = "目標視窗",
        delay_sec: float = 0.0,
    ) -> Tuple[Image.Image, CaptureResult]:
        """指定視窗擷取（支援指定視窗矩形與標題紀錄）。"""
        img, res = self.capture_region(
            rect_logical=window_rect,
            delay_sec=delay_sec,
            mode_label="window",
        )
        res.notes = f"視窗擷取: {window_title}"
        return img, res

    def capture_object(
        self,
        object_rect: Tuple[int, int, int, int],
        object_name: str = "UI_物件",
        delay_sec: float = 0.0,
    ) -> Tuple[Image.Image, CaptureResult]:
        """物件擷取（擷取指定控制項/面板區域）。"""
        img, res = self.capture_region(
            rect_logical=object_rect,
            delay_sec=delay_sec,
            mode_label="object",
        )
        res.notes = f"物件擷取: {object_name}"
        return img, res

    def capture_scrolling_window(
        self,
        segment_rects: List[Tuple[int, int, int, int]],
        overlap_px: int = 40,
        delay_per_step_sec: float = 0.0,
    ) -> Tuple[Image.Image, CaptureResult]:
        """捲動視窗擷取：依序擷取多段視窗畫面並拼接為完整長圖。"""
        if not segment_rects:
            raise ValueError("segment_rects 不可為空")
        frames: List[Image.Image] = []
        for idx, r in enumerate(segment_rects):
            if idx > 0 and delay_per_step_sec > 0:
                time.sleep(min(delay_per_step_sec, 5.0))
            seg_img, _ = self.capture_region(rect_logical=r, mode_label="scrolling_step")
            frames.append(seg_img)

        stitched = stitch_scroll_frames(frames, overlap_px=overlap_px)
        first_r = segment_rects[0]
        res = CaptureResult(
            mode="scrolling_window",
            image_path=None,
            width=stitched.width,
            height=stitched.height,
            dpi_scale=1.0,
            screen_index=self.last_screen_index,
            rect_logical=(first_r[0], first_r[1], stitched.width, stitched.height),
            captured_at=datetime.now().isoformat(timespec="seconds"),
            notes=f"捲動拼接完成，共 {len(frames)} 段，重疊 {overlap_px}px",
        )
        self.last_capture = res
        self._last_pil_image = stitched.copy()
        return stitched, res

    def save_image(self, image: Image.Image, target_path: Optional[Path] = None, fmt: str = "PNG") -> Path:
        """儲存或另存新檔。"""
        if target_path is None:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            ext = fmt.lower().lstrip(".")
            target_path = self.output_dir / f"capture_{stamp}.{ext}"
        out = Path(target_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(out):
            raise FileExistsError(f"目的檔已存在，未覆寫：{out}")
        save_fmt = fmt.upper()
        # Encode and verify in a private same-volume staging directory.
        # Publication MUST be atomic and no-clobber even after the early check.
        with tempfile.TemporaryDirectory(prefix=".prismora-capture-", dir=out.parent) as work:
            staged = Path(work) / "capture.tmp"
            with staged.open("xb") as f:
                if save_fmt in ("JPG", "JPEG"):
                    image.convert("RGB").save(f, format="JPEG", quality=95)
                else:
                    image.save(f, format=save_fmt)
                f.flush()
                os.fsync(f.fileno())
            with Image.open(staged) as probe:
                probe.verify()
            if os.name == "nt":
                os.rename(staged, out)  # Windows rename refuses existing targets.
            else:
                os.link(staged, out)  # Atomic no-clobber; fail closed if unsupported.
        if self.last_capture is not None:
            self.last_capture.image_path = str(out.resolve())
        return out

    def copy_to_clipboard(self, image: Image.Image) -> bool:
        """複製影像至系統剪貼簿（無 GUI 環境下回傳 False）。"""
        if HAS_PYSIDE6 and QGuiApplication.instance() is not None:
            cb = QGuiApplication.clipboard()
            if cb is not None:
                cb.setImage(pil_to_qimage(image))
                return True
        return False

    def send_to_editor(self, image: Image.Image, result: Optional[CaptureResult] = None) -> bool:
        """擷取後直接進入影像編輯器。"""
        cap_res = result or self.last_capture
        if self.on_open_editor is not None and cap_res is not None:
            self.on_open_editor(image.copy(), cap_res)
            return True
        return False


if HAS_PYSIDE6:

    class ScreenCaptureMainWindow(QMainWindow):
        """HyperSnap 8 風格螢幕擷取獨立視窗（繁體中文、深灰色極簡 UI）。"""

        capture_ready = Signal(object, object)

        def __init__(
            self,
            service: Optional[ScreenCaptureService] = None,
            on_open_editor: Optional[Callable[[Image.Image, CaptureResult], None]] = None,
        ) -> None:
            super().__init__()
            self.service = service or ScreenCaptureService(on_open_editor=on_open_editor)
            self._current_image: Optional[Image.Image] = None
            self._current_result: Optional[CaptureResult] = None
            from build_info import PRODUCT_NAME, VERSION
            self.setWindowTitle(f"{PRODUCT_NAME} V{VERSION} — 螢幕擷取工具")
            self.resize(860, 580)
            self.setStyleSheet(DARK_THEME_QSS)
            self._build_ui()

        def _build_ui(self) -> None:
            central = QWidget(self)
            self.setCentralWidget(central)
            root_layout = QVBoxLayout(central)

            top_bar = QHBoxLayout()
            self.mode_combo = QComboBox()
            self.mode_combo.addItems(
                [
                    "全螢幕擷取",
                ]
            )
            self.delay_spin = QSpinBox()
            self.delay_spin.setRange(0, 15)
            self.delay_spin.setSuffix(" 秒延遲")

            self.auto_edit_chk = QCheckBox("擷取後直接進入影像編輯器")
            self.auto_edit_chk.setChecked(True)

            btn_capture = QPushButton("開始擷取")
            btn_capture.clicked.connect(self.on_trigger_capture)

            btn_copy = QPushButton("複製至剪貼簿")
            btn_copy.clicked.connect(self.on_copy_clipboard)

            btn_save = QPushButton("儲存")
            btn_save.clicked.connect(self.on_save_image)

            btn_save_as = QPushButton("另存新檔")
            btn_save_as.clicked.connect(self.on_save_as_image)

            btn_edit = QPushButton("送入影像編輯器")
            btn_edit.clicked.connect(self.on_open_editor_clicked)

            for w in [
                QLabel("擷取模式："),
                self.mode_combo,
                self.delay_spin,
                self.auto_edit_chk,
                btn_capture,
                btn_copy,
                btn_save,
                btn_save_as,
                btn_edit,
            ]:
                top_bar.addWidget(w)

            root_layout.addLayout(top_bar)

            self.preview_label = QLabel("尚未擷取畫面 — 請選擇模式並點擊「開始擷取」")
            self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.preview_label.setMinimumHeight(440)
            self.preview_label.setStyleSheet("background-color: #16171A; border: 1px solid #3A3D44;")
            root_layout.addWidget(self.preview_label)

            self.status_label = QLabel("就緒（繁體中文 / Noto Sans TC / 深灰色極簡介面）")
            self.status_label.setObjectName("StatusLabel")
            root_layout.addWidget(self.status_label)

        def _update_preview(self, img: Image.Image) -> None:
            qimg = pil_to_qimage(img)
            pm = QPixmap.fromImage(qimg).scaled(
                self.preview_label.width() - 16,
                self.preview_label.height() - 16,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.preview_label.setPixmap(pm)

        def on_trigger_capture(self) -> None:
            mode_text = self.mode_combo.currentText()
            delay = float(self.delay_spin.value())
            try:
                img, res = self.service.capture_fullscreen(delay_sec=delay)

                self._current_image = img
                self._current_result = res
                self._update_preview(img)
                self.status_label.setText(f"已完成：{mode_text}（{img.width}x{img.height}）")
                self.capture_ready.emit(img, res)
                if self.auto_edit_chk.isChecked():
                    self.service.send_to_editor(img, res)
            except Exception as exc:
                QMessageBox.warning(self, "擷取提示", str(exc))

        def on_copy_clipboard(self) -> None:
            if self._current_image is None:
                return
            if self.service.copy_to_clipboard(self._current_image):
                self.status_label.setText("已複製影像至剪貼簿")
            else:self.status_label.setText("剪貼簿不可用")

        def on_save_image(self) -> None:
            if self._current_image is None:
                return
            try:
                saved = self.service.save_image(self._current_image, fmt="PNG")
            except Exception as exc:
                QMessageBox.warning(self, "儲存失敗", str(exc))
                return
            self.status_label.setText(f"已儲存：{saved}")

        def on_save_as_image(self) -> None:
            if self._current_image is None:
                return
            path_str, _ = QFileDialog.getSaveFileName(
                self, "另存新檔（不覆寫）", str(self.service.output_dir / "capture.png"), "PNG (*.png);;JPG (*.jpg);;BMP (*.bmp)",
                options=QFileDialog.Option.DontConfirmOverwrite
            )
            if path_str:
                ext = Path(path_str).suffix.lstrip(".") or "PNG"
                try:
                    saved = self.service.save_image(self._current_image, Path(path_str), fmt=ext)
                except Exception as exc:
                    QMessageBox.warning(self, "另存失敗", str(exc))
                    return
                self.status_label.setText(f"已另存新檔：{saved}")

        def on_open_editor_clicked(self) -> None:
            if self._current_image is not None:
                self.service.send_to_editor(self._current_image, self._current_result)


def create_capture_app(
    on_open_editor: Optional[Callable[[Image.Image, CaptureResult], None]] = None,
) -> Tuple[QApplication, ScreenCaptureMainWindow]:
    if not HAS_PYSIDE6:
        raise RuntimeError("PySide6 未安裝，無法啟動圖形介面")
    app = QApplication.instance() or QApplication(sys.argv)
    win = ScreenCaptureMainWindow(on_open_editor=on_open_editor)
    return app, win
