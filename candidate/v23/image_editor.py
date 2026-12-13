"""
PHOTO_MANAGER V2.3 Beta 10 — 影像編輯器模組 (image_editor.py)
參考 HyperSnap 8 操作設計，採獨立模組架構（不修改既有 main.py）。

功能支援：
- 左側工具列、中央畫布、右側物件屬性及圖層
- 選取、移動、縮放物件
- 直線、箭頭、雙向箭頭
- 矩形、圓角矩形、橢圓、多邊形
- 自由繪圖、文字、對話框
- 螢光筆、填色、滴管
- 線條粗細、顏色、虛線
- 工程尺寸標註（數值可手動輸入）
- 自動流水號標註
- 馬賽克及模糊
- 裁切、旋轉、翻轉
- 影像及畫布尺寸調整
- 物件圖層及前後順序
- Undo / Redo
- 可再次編輯的專案檔（.pmproj.json）
- 複製影像至剪貼簿
- 儲存 PNG / JPG / BMP
- 預設絕不覆蓋原始照片（另存新檔或指定新路徑）
"""

from __future__ import annotations

import copy
import json
import math
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter

try:
    from PySide6.QtCore import Qt, QRectF
    from PySide6.QtGui import QImage, QPixmap, QPainter, QPen, QColor
    from PySide6.QtWidgets import (
        QApplication,
        QDoubleSpinBox,
        QFileDialog,
        QHBoxLayout,
        QLabel,
        QLineEdit, QInputDialog,
        QListWidget,
        QMainWindow, QMessageBox,
        QPushButton,
        QSpinBox,
        QVBoxLayout,
        QWidget,
    )
    HAS_PYSIDE6 = True
except ImportError:
    HAS_PYSIDE6 = False


SUPPORTED_TOOLS = [
    "select",
    "line",
    "arrow",
    "double_arrow",
    "rect",
    "round_rect",
    "ellipse",
    "polygon",
    "freehand",
    "text",
    "callout",
    "highlighter",
    "fill",
    "eyedropper",
    "dimension",
    "callout_number",
    "mosaic",
    "blur",
]


@dataclass
class CanvasObject:
    obj_id: str
    tool: str
    x: float
    y: float
    width: float
    height: float
    color: str = "#FF5A5F"
    fill_color: Optional[str] = None
    stroke_width: int = 3
    dashed: bool = False
    text: str = ""
    dimension_value: str = ""
    callout_index: Optional[int] = None
    points: List[Tuple[float, float]] = field(default_factory=list)
    visible: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CanvasObject":
        d = dict(data)
        d["points"] = [tuple(pt) for pt in d.get("points", [])]
        return cls(**d)


class ImageEditorEngine:
    """
    獨立影像與向量標註編輯引擎（支援 Undo/Redo、專案檔儲存/載入、尺寸調整、裁切/旋轉/翻轉）。
    預設絕不覆蓋原始輸入檔案。
    """

    def __init__(self, width: int = 1024, height: int = 768, bg_color: Tuple[int, int, int, int] = (32, 34, 38, 255)) -> None:
        if width <= 0 or height <= 0:
            raise ValueError("畫布寬高必須大於 0")
        self.source_path: Optional[Path] = None
        self.base_image: Image.Image = Image.new("RGBA", (width, height), bg_color)
        self.objects: List[CanvasObject] = []
        self.selected_id: Optional[str] = None
        self.active_tool: str = "select"
        self.stroke_width: int = 3
        self.stroke_color: str = "#FF5A5F"
        self.fill_color: Optional[str] = None
        self.dashed: bool = False
        self.next_callout_num: int = 1
        self._obj_counter: int = 0
        self._undo_stack: List[Dict[str, Any]] = []
        self._redo_stack: List[Dict[str, Any]] = []

    HISTORY_LIMIT = 64
    HISTORY_IMAGE_BYTES = 128 * 1024 * 1024

    def _trim_history(self, stack):
        # PIL RGBA image bytes only; annotations and Qt render buffers
        # are separate. Keep the newest undo/redo even for huge images.
        while len(stack)>self.HISTORY_LIMIT:
            stack.pop(0)
        while len(stack)>1:
            images={id(row["base_image"]):row["base_image"] for row in stack}
            retained=sum(im.width*im.height*4 for im in images.values())
            if retained<=self.HISTORY_IMAGE_BYTES:break
            stack.pop(0)

    def _snapshot(self) -> Dict[str, Any]:
        return {
            "source_path": str(self.source_path) if self.source_path else None,
            "base_image": self.base_image,
            "objects": [copy.deepcopy(o) for o in self.objects],
            "selected_id": self.selected_id,
            "active_tool": self.active_tool,
            "stroke_width": self.stroke_width,
            "stroke_color": self.stroke_color,
            "fill_color": self.fill_color,
            "dashed": self.dashed,
            "next_callout_num": self.next_callout_num,
            "obj_counter": self._obj_counter,
        }

    def _restore_snapshot(self, snap: Dict[str, Any]) -> None:
        self.source_path = Path(snap["source_path"]) if snap["source_path"] else None
        self.base_image = snap["base_image"]
        self.objects = [copy.deepcopy(o) for o in snap["objects"]]
        self.selected_id = snap["selected_id"]
        self.active_tool = snap["active_tool"]
        self.stroke_width = snap["stroke_width"]
        self.stroke_color = snap["stroke_color"]
        self.fill_color = snap["fill_color"]
        self.dashed = snap["dashed"]
        self.next_callout_num = snap["next_callout_num"]
        self._obj_counter = snap["obj_counter"]

    def push_undo(self) -> None:
        self._undo_stack.append(self._snapshot())
        self._trim_history(self._undo_stack)
        self._redo_stack.clear()

    def undo(self) -> bool:
        if not self._undo_stack:
            return False
        self._redo_stack.append(self._snapshot())
        self._trim_history(self._redo_stack)
        prev = self._undo_stack.pop()
        self._restore_snapshot(prev)
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        self._undo_stack.append(self._snapshot())
        self._trim_history(self._undo_stack)
        nxt = self._redo_stack.pop()
        self._restore_snapshot(nxt)
        return True

    def load_image(self, image_path: Path | str) -> None:
        p = Path(image_path)
        if not p.exists() or not p.is_file():
            raise FileNotFoundError(f"找不到影像檔案: {p}")
        with Image.open(p) as im:
            self.base_image = im.convert("RGBA")
        self.source_path = p.resolve()
        self.objects.clear()
        self._undo_stack.clear()
        self._redo_stack.clear()

    def set_tool(self, tool: str) -> None:
        if tool not in SUPPORTED_TOOLS and tool != "crop":
            raise ValueError(f"不支援的工具: {tool}")
        self.active_tool = tool

    def add_object(
        self,
        tool: str,
        x: float,
        y: float,
        width: float,
        height: float,
        color: Optional[str] = None,
        fill_color: Optional[str] = None,
        stroke_width: Optional[int] = None,
        dashed: Optional[bool] = None,
        text: str = "",
        dimension_value: str = "",
        points: Optional[List[Tuple[float, float]]] = None,
    ) -> CanvasObject:
        if tool not in SUPPORTED_TOOLS:
            raise ValueError(f"不支援的物件工具: {tool}")
        self.push_undo()
        self._obj_counter += 1
        callout_idx: Optional[int] = None
        if tool == "callout_number":
            callout_idx = self.next_callout_num
            self.next_callout_num += 1
            if not text:
                text = str(callout_idx)

        dim_str = dimension_value
        if tool == "dimension" and not dim_str:
            dist = math.hypot(width, height)
            dim_str = f"{dist:.1f} px"

        obj = CanvasObject(
            obj_id=f"obj_{self._obj_counter:04d}",
            tool=tool,
            x=float(x),
            y=float(y),
            width=float(width),
            height=float(height),
            color=color or self.stroke_color,
            fill_color=fill_color if fill_color is not None else self.fill_color,
            stroke_width=stroke_width if stroke_width is not None else self.stroke_width,
            dashed=dashed if dashed is not None else self.dashed,
            text=text,
            dimension_value=dim_str,
            callout_index=callout_idx,
            points=list(points) if points else [],
        )
        self.objects.append(obj)
        self.selected_id = obj.obj_id
        return obj

    def select_at(self, x, y, tolerance=6):
        self.selected_id = None
        for obj in reversed(self.objects):
            if not obj.visible:
                continue
            pts = obj.points if obj.tool in ('freehand','polygon') and obj.points else [(obj.x,obj.y),(obj.x+obj.width,obj.y+obj.height)]
            xs,ys=zip(*pts)
            pad=max(tolerance,obj.stroke_width,12 if obj.tool=='callout_number' else 0)
            if min(xs)-pad <= x <= max(xs)+pad and min(ys)-pad <= y <= max(ys)+pad:
                self.selected_id=obj.obj_id
                break
        return self.selected_id

    def update_style(self, obj_id, color, stroke_width):
        from PIL import ImageColor
        ImageColor.getrgb(color)
        if not 1 <= stroke_width <= 30:
            raise ValueError('Invalid stroke width')
        for obj in self.objects:
            if obj.obj_id == obj_id:
                self.push_undo()
                obj.color=color
                obj.stroke_width=stroke_width
                return True
        return False

    def move_object(self, obj_id: str, dx: float, dy: float) -> bool:
        for obj in self.objects:
            if obj.obj_id == obj_id:
                self.push_undo()
                obj.x += float(dx)
                obj.y += float(dy)
                obj.points = [(px + dx, py + dy) for px, py in obj.points]
                return True
        return False

    def resize_object(self, obj_id: str, new_width: float, new_height: float) -> bool:
        if not all(math.isfinite(v) and v > 0 for v in (new_width, new_height)):
            raise ValueError("物件縮放寬高必須大於 0")
        for obj in self.objects:
            if obj.obj_id == obj_id:
                self.push_undo()
                if obj.points:
                    sx = new_width / obj.width if obj.width else 1.0
                    sy = new_height / obj.height if obj.height else 1.0
                    obj.points = [(obj.x + (px-obj.x)*sx, obj.y + (py-obj.y)*sy) for px, py in obj.points]
                obj.width = float(new_width)
                obj.height = float(new_height)
                return True
        return False

    def set_dimension_value(self, obj_id: str, value: str) -> bool:
        for obj in self.objects:
            if obj.obj_id == obj_id:
                self.push_undo()
                obj.dimension_value = value
                return True
        return False

    def bring_forward(self, obj_id: str) -> bool:
        for idx, obj in enumerate(self.objects):
            if obj.obj_id == obj_id and idx < len(self.objects) - 1:
                self.push_undo()
                self.objects[idx], self.objects[idx + 1] = self.objects[idx + 1], self.objects[idx]
                return True
        return False

    def send_backward(self, obj_id: str) -> bool:
        for idx, obj in enumerate(self.objects):
            if obj.obj_id == obj_id and idx > 0:
                self.push_undo()
                self.objects[idx], self.objects[idx - 1] = self.objects[idx - 1], self.objects[idx]
                return True
        return False

    def _map_annotations(self, transform):
        """Map editable geometry. Text/number labels remain readable, not rasterized."""
        for obj in self.objects:
            x,y,w,h=obj.x,obj.y,obj.width,obj.height
            origin=transform(x,y)
            end=transform(x+w,y+h)
            obj.points=[transform(px,py) for px,py in obj.points]
            if obj.tool in ('line','arrow','double_arrow','dimension'):
                obj.x,obj.y=origin
                obj.width,obj.height=end[0]-origin[0],end[1]-origin[1]
            elif obj.tool in ('text','callout_number'):
                obj.x,obj.y=origin
            else:
                corners=[origin,end,transform(x+w,y),transform(x,y+h)]
                xs,ys=zip(*corners)
                obj.x,obj.y=min(xs),min(ys)
                obj.width,obj.height=max(xs)-obj.x,max(ys)-obj.y

    def crop_image(self, left: int, top: int, right: int, bottom: int) -> None:
        if not (0 <= left < right <= self.base_image.width and 0 <= top < bottom <= self.base_image.height):
            raise ValueError("裁切範圍無效")
        self.push_undo()
        self.base_image = self.base_image.crop((left, top, right, bottom)).convert("RGBA")
        self._map_annotations(lambda x,y:(x-left,y-top))

    def rotate_image(self, angle_degrees: float) -> None:
        if not math.isfinite(angle_degrees):raise ValueError('旋轉角度無效')
        angle=angle_degrees % 360
        if not angle:return
        if self.objects and angle % 90:raise ValueError('含標註時支援90度倍數旋轉')
        w,h=self.base_image.size
        self.push_undo()
        self.base_image = self.base_image.rotate(-angle, expand=True)
        if angle==90:self._map_annotations(lambda x,y:(h-1-y,x))
        elif angle==180:self._map_annotations(lambda x,y:(w-1-x,h-1-y))
        elif angle==270:self._map_annotations(lambda x,y:(y,w-1-x))

    def flip_image(self, horizontal: bool = True) -> None:
        self.push_undo()
        w,h=self.base_image.size
        method = Image.Transpose.FLIP_LEFT_RIGHT if horizontal else Image.Transpose.FLIP_TOP_BOTTOM
        self.base_image = self.base_image.transpose(method)
        self._map_annotations((lambda x,y:(w-1-x,y)) if horizontal else (lambda x,y:(x,h-1-y)))

    def resize_image_and_canvas(self, new_width: int, new_height: int, scale_content: bool = True) -> None:
        if not all(math.isfinite(v) and v > 0 for v in (new_width, new_height)):
            raise ValueError("新尺寸必須大於 0")
        self.push_undo()
        old_w, old_h = self.base_image.size
        if scale_content:
            self.base_image = self.base_image.resize((new_width, new_height), Image.Resampling.LANCZOS)
            sx = new_width / max(1, old_w)
            sy = new_height / max(1, old_h)
            for obj in self.objects:
                obj.x *= sx
                obj.y *= sy
                obj.width *= sx
                obj.height *= sy
                obj.points = [(x*sx,y*sy) for x,y in obj.points]
        else:
            expanded = Image.new("RGBA", (new_width, new_height), (32, 34, 38, 255))
            expanded.paste(self.base_image, (0, 0))
            self.base_image = expanded

    def sample_color_hex(self, x: int, y: int) -> str:
        """滴管取色：回傳指定座標的 HEX 色碼。"""
        cx = max(0, min(self.base_image.width - 1, int(x)))
        cy = max(0, min(self.base_image.height - 1, int(y)))
        r, g, b, _ = self.base_image.getpixel((cx, cy))
        return f"#{r:02X}{g:02X}{b:02X}"

    def flood_fill_canvas(self, x: int, y: int, hex_color: str = "#2B6CB0") -> None:
        """填色工具：對底圖指定點執行泛洪填色。"""
        self.push_undo()
        rgb = tuple(int(hex_color.lstrip("#")[i : i + 2], 16) for i in (0, 2, 4))
        rgba = (rgb[0], rgb[1], rgb[2], 255)
        cx = max(0, min(self.base_image.width - 1, int(x)))
        cy = max(0, min(self.base_image.height - 1, int(y)))
        updated=self.base_image.copy()
        ImageDraw.floodfill(updated, (cx, cy), rgba, thresh=20)
        self.base_image=updated

    def _apply_mosaic_or_blur(self, canvas: Image.Image, obj: CanvasObject) -> None:
        x0 = max(0, int(min(obj.x, obj.x + obj.width)))
        y0 = max(0, int(min(obj.y, obj.y + obj.height)))
        x1 = min(canvas.width, int(max(obj.x, obj.x + obj.width)))
        y1 = min(canvas.height, int(max(obj.y, obj.y + obj.height)))
        if x1 <= x0 or y1 <= y0:
            return
        region = canvas.crop((x0, y0, x1, y1))
        if obj.tool == "mosaic":
            block = max(4, obj.stroke_width * 3)
            sw = max(1, region.width // block)
            sh = max(1, region.height // block)
            small = region.resize((sw, sh), Image.Resampling.NEAREST)
            processed = small.resize((region.width, region.height), Image.Resampling.NEAREST)
        else:
            radius = max(2.0, float(obj.stroke_width * 2))
            processed = region.filter(ImageFilter.GaussianBlur(radius=radius))
        canvas.paste(processed, (x0, y0))

    def render_image(self) -> Image.Image:
        """合成底圖與所有可見物件，回傳最終 RGBA 影像。"""
        out = self.base_image.copy()
        draw = ImageDraw.Draw(out, "RGBA")

        for obj in self.objects:
            if not obj.visible:
                continue
            if obj.tool in ("mosaic", "blur"):
                self._apply_mosaic_or_blur(out, obj)
                continue

            x0, y0 = obj.x, obj.y
            x1, y1 = obj.x + obj.width, obj.y + obj.height
            stroke = obj.color
            w = max(1, obj.stroke_width)

            if obj.tool == "line":
                draw.line([(x0, y0), (x1, y1)], fill=stroke, width=w)
            elif obj.tool in ("arrow", "double_arrow"):
                draw.line([(x0, y0), (x1, y1)], fill=stroke, width=w)
                ang = math.atan2(y1 - y0, x1 - x0)
                head_len = max(10.0, w * 3.5)
                for tip_x, tip_y, direction in [(x1, y1, 1.0)] + ([(x0, y0, -1.0)] if obj.tool == "double_arrow" else []):
                    a1 = ang + direction * (math.pi * 0.82)
                    a2 = ang - direction * (math.pi * 0.82)
                    p1 = (tip_x + head_len * math.cos(a1), tip_y + head_len * math.sin(a1))
                    p2 = (tip_x + head_len * math.cos(a2), tip_y + head_len * math.sin(a2))
                    draw.polygon([(tip_x, tip_y), p1, p2], fill=stroke)
            elif obj.tool == "rect":
                draw.rectangle([x0, y0, x1, y1], outline=stroke, fill=obj.fill_color, width=w)
            elif obj.tool == "round_rect":
                draw.rounded_rectangle([x0, y0, x1, y1], radius=12, outline=stroke, fill=obj.fill_color, width=w)
            elif obj.tool == "ellipse":
                draw.ellipse([x0, y0, x1, y1], outline=stroke, fill=obj.fill_color, width=w)
            elif obj.tool == "polygon" and len(obj.points) >= 3:
                draw.polygon(obj.points, outline=stroke, fill=obj.fill_color)
            elif obj.tool == "freehand" and len(obj.points) >= 2:
                draw.line(obj.points, fill=stroke, width=w)
            elif obj.tool == "highlighter":
                draw.rectangle([x0, y0, x1, y1], fill=(255, 235, 59, 95))
            elif obj.tool == "text":
                draw.text((x0, y0), obj.text or "文字", fill=stroke)
            elif obj.tool == "callout":
                draw.rounded_rectangle([x0, y0, x1, y1], radius=8, outline=stroke, fill=(38, 40, 44, 230), width=w)
                draw.text((x0 + 8, y0 + 6), obj.text or "說明", fill="#FFFFFF")
            elif obj.tool == "dimension":
                draw.line([(x0, y0), (x1, y1)], fill="#63B3ED", width=max(2, w))
                label = obj.dimension_value or f"{math.hypot(obj.width, obj.height):.1f} px"
                draw.text(((x0 + x1) / 2.0 + 4, (y0 + y1) / 2.0 - 14), label, fill="#90CDF4")
            elif obj.tool == "callout_number":
                r = max(12.0, w * 4.0)
                draw.ellipse([x0 - r, y0 - r, x0 + r, y0 + r], fill=stroke, outline="#FFFFFF", width=2)
                draw.text((x0 - 4, y0 - 7), str(obj.callout_index or 1), fill="#FFFFFF")

        return out

    def save_project(self, project_path):
        import base64, io, os, tempfile
        p = Path(project_path)
        if not str(p).endswith('.json'):
            p = Path(f'{p}.pmproj.json')
        if self.source_path and p.resolve() == self.source_path.resolve():
            raise ValueError('Cannot overwrite source image')
        buf = io.BytesIO()
        self.base_image.save(buf, format='PNG')
        payload = dict(version='2.3-beta11-dev31', source_path=str(self.source_path) if self.source_path else None, canvas_size=list(self.base_image.size), next_callout_num=self.next_callout_num, objects=[o.to_dict() for o in self.objects], base_image_png=base64.b64encode(buf.getvalue()).decode('ascii'))
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=p.parent, delete=False) as f:
                tmp = Path(f.name)
                json.dump(payload, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, p)
        finally:
            if tmp is not None and tmp.exists():
                tmp.unlink()
        return p

    def load_project(self, project_path):
        import base64, io
        data = json.loads(Path(project_path).read_text(encoding='utf-8'))
        size = tuple(map(int, data.get('canvas_size', [1024, 768])))
        if len(size) != 2 or min(size) <= 0 or size[0]*size[1] > 100_000_000:
            raise ValueError('Invalid canvas size')
        source = Path(data['source_path']) if data.get('source_path') else None
        if 'base_image_png' in data:
            with Image.open(io.BytesIO(base64.b64decode(data['base_image_png'], validate=True))) as im:
                if im.format != 'PNG' or im.size != size:
                    raise ValueError('Invalid embedded canvas')
                image = im.convert('RGBA')
        elif source is not None and source.is_file():
            with Image.open(source) as im:
                image = im.convert('RGBA').resize(size)
        else:
            image = Image.new('RGBA', size, (32, 34, 38, 255))
        objects = [CanvasObject.from_dict(item) for item in data.get('objects', [])]
        ids = [o.obj_id for o in objects]
        if len(ids) != len(set(ids)):
            raise ValueError('Duplicate object IDs')
        counter = max([int(i[4:]) for i in ids if i.startswith('obj_') and i[4:].isdigit()] + [0])
        next_num = max([int(data.get('next_callout_num', 1)), 1] + [int(o.callout_index)+1 for o in objects if o.callout_index is not None])
        self.base_image, self.source_path, self.objects = image, source, objects
        self._obj_counter, self.next_callout_num = counter, next_num
        self.selected_id = None
        self.active_tool = 'select'
        self._undo_stack.clear()
        self._redo_stack.clear()

    def export_image(self, target_path: Path | str, fmt: str = "PNG") -> Path:
        """
        匯出影像（PNG / JPG / BMP）。
        預設絕不覆蓋原始照片：若 target_path 與 source_path 相同，自動加上 `_edited` 後綴。
        """
        import os,tempfile
        from takeout import reject_links
        from organize import file_identity,native_move
        out=reject_links(Path(target_path))
        if self.source_path is not None and out.resolve()==self.source_path.resolve():
            out=out.with_name(f"{out.stem}_edited{out.suffix}")
        if out.exists() or out.is_symlink():raise FileExistsError(str(out))
        out.parent.mkdir(parents=True,exist_ok=True)
        rendered=self.render_image()
        ext=fmt.upper().lstrip(".")
        fd,raw=tempfile.mkstemp(prefix='.prismora_editor_',suffix='.tmp',dir=out.parent)
        tmp=Path(raw)
        try:
            with os.fdopen(fd,'wb') as stream:
                if ext in ('JPG','JPEG'):
                    rendered.convert('RGB').save(stream,format='JPEG',quality=95)
                elif ext=='BMP':
                    rendered.convert('RGB').save(stream,format='BMP')
                else:
                    rendered.save(stream,format='PNG')
                stream.flush();os.fsync(stream.fileno())
            with Image.open(tmp) as check:check.verify()
            native_move(tmp,out,file_identity(tmp))
        finally:
            if tmp.exists():tmp.unlink()
        return out


if HAS_PYSIDE6:

    class InteractiveCanvas(QLabel):
        def __init__(self, editor):
            super().__init__(); self.editor=editor; self.start=None; self.points=[]; self.resize_target=None
            self.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.setMinimumSize(320,240)
        def refresh(self):
            im=self.editor.engine.render_image().convert('RGBA'); w,h=im.size
            pix=QPixmap.fromImage(QImage(im.tobytes(),w,h,w*4,QImage.Format.Format_RGBA8888).copy())
            pix=pix.scaled(self.size(),Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
            obj=self.selected_resize_object()
            if obj is not None:
                sx,sy=pix.width()/w,pix.height()/h
                painter=QPainter(pix)
                painter.setPen(QPen(QColor('#56b9ff'),1,Qt.PenStyle.DashLine))
                painter.drawRect(QRectF(obj.x*sx,obj.y*sy,obj.width*sx,obj.height*sy))
                painter.fillRect(QRectF((obj.x+obj.width)*sx-4,(obj.y+obj.height)*sy-4,8,8),QColor('#56b9ff'))
                painter.end()
            self.setPixmap(pix)
        def selected_resize_object(self):
            e=self.editor.engine
            if e.active_tool!='select':return None
            return next((o for o in e.objects if o.obj_id==e.selected_id and o.visible and o.width>0 and o.height>0 and o.tool in ('rect','round_rect','ellipse','freehand','polygon','mosaic','blur','highlighter')),None)
        def on_resize_handle(self,event,obj):
            pix=self.pixmap(); im=self.editor.engine.base_image
            if pix.isNull():return False
            x=(self.width()-pix.width())/2+(obj.x+obj.width)*pix.width()/im.width
            y=(self.height()-pix.height())/2+(obj.y+obj.height)*pix.height()/im.height
            return abs(event.position().x()-x)<=8 and abs(event.position().y()-y)<=8
        def resizeEvent(self,event):
            super().resizeEvent(event); self.refresh()
        def position(self,event):
            pix=self.pixmap(); w,h=pix.width(),pix.height()
            if not w or not h:return None
            x=event.position().x()-(self.width()-w)/2; y=event.position().y()-(self.height()-h)/2
            if not (0<=x<w and 0<=y<h):return None
            im=self.editor.engine.base_image
            return x*im.width/w,y*im.height/h
        def mousePressEvent(self,event):
            if event.button()==Qt.MouseButton.LeftButton:
                self.resize_target=None
                obj=self.selected_resize_object()
                if obj is not None and self.on_resize_handle(event,obj):
                    self.resize_target=(obj.obj_id,obj.x,obj.y);return
                self.start=self.position(event);self.points=[self.start] if self.start else []
                if self.editor.engine.active_tool=="select" and self.start is not None:
                    self.editor.engine.select_at(*self.start); self.editor.refresh_canvas()
        def mouseMoveEvent(self,event):
            if self.start is not None:
                pt=self.position(event)
                if pt:self.points.append(pt)
        def mouseReleaseEvent(self,event):
            if self.resize_target is not None:
                oid,x,y=self.resize_target;self.resize_target=None
                b=self.position(event)
                if b is not None:self.editor.engine.resize_object(oid,max(1,b[0]-x),max(1,b[1]-y))
                self.editor.refresh_canvas();return
            a=self.start;self.start=None;b=self.position(event)
            if a is None or b is None:return
            e=self.editor.engine;t=e.active_tool
            if t=='crop':
                x0,y0=map(int,(min(a[0],b[0]),min(a[1],b[1])))
                x1,y1=map(math.ceil,(max(a[0],b[0]),max(a[1],b[1])))
                if x1>x0 and y1>y0:self.editor.transform_base(e.crop_image,x0,y0,x1,y1)
                return
            if t=='select':
                if e.selected_id and a!=b:e.move_object(e.selected_id,b[0]-a[0],b[1]-a[1])
                self.editor.refresh_canvas();return
            if t not in ('line','arrow','double_arrow','rect','round_rect','ellipse','freehand','text','callout','highlighter','dimension','callout_number','mosaic','blur'):return
            x,y=a;dx,dy=b[0]-x,b[1]-y
            if t not in ('line','arrow','double_arrow','dimension'):
                x,y=min(x,b[0]),min(y,b[1]);dx,dy=abs(dx),abs(dy)
            text=''
            if t in ('text','callout'):
                text,ok=QInputDialog.getText(self,'文字','內容')
                if not ok:return
            e.add_object(t,x,y,max(1,dx) if t not in ('line','arrow','double_arrow','dimension') else dx,max(1,dy) if t not in ('line','arrow','double_arrow','dimension') else dy,stroke_width=self.editor.stroke_spin.value(),text=text,dimension_value=self.editor.dim_input.text() if t=='dimension' else '',points=self.points+[b])
            self.editor.refresh_canvas()

    class ImageEditorWindow(QMainWindow):
        """HyperSnap 8 風格獨立影像編輯器視窗（左工具列 / 中畫布 / 右屬性與圖層）。"""

        def __init__(self, engine: Optional[ImageEditorEngine] = None) -> None:
            super().__init__()
            self.engine = engine or ImageEditorEngine()
            from build_info import PRODUCT_NAME, VERSION
            self.setWindowTitle(f"{PRODUCT_NAME} V{VERSION} — 影像編輯器")
            self.resize(1200, 760)
            self.setStyleSheet(
                """
                QWidget { background-color: #1E1F22; color: #E6E8EC; font-family: "Noto Sans TC", sans-serif; }
                QPushButton { background-color: #32353B; border: 1px solid #474B54; border-radius: 4px; padding: 5px 8px; }
                QPushButton:hover { background-color: #3E424A; }
                """
            )
            self._build_ui()

        def _build_ui(self) -> None:
            central = QWidget(self)
            self.setCentralWidget(central)
            main_hbox = QHBoxLayout(central)

            # 左側工具列
            left_panel = QVBoxLayout()
            left_panel.addWidget(QLabel("繪圖與標註工具"))
            tool_labels = [
                ("選取", "select"),
                ("直線", "line"),
                ("箭頭", "arrow"),
                ("雙向箭頭", "double_arrow"),
                ("矩形", "rect"),
                ("圓角矩形", "round_rect"),
                ("橢圓", "ellipse"),
                ("多邊形", "polygon"),
                ("自由繪圖", "freehand"),
                ("文字", "text"),
                ("對話框", "callout"),
                ("螢光筆", "highlighter"),
                ("填色", "fill"),
                ("滴管", "eyedropper"),
                ("工程尺寸標註", "dimension"),
                ("流水號標註", "callout_number"),
                ("馬賽克", "mosaic"),
                ("模糊", "blur"),
            ]
            for label, code in tool_labels:
                btn = QPushButton(label)
                btn.clicked.connect(lambda _checked=False, c=code: self.engine.set_tool(c))
                btn.setEnabled(code not in ("polygon","fill","eyedropper"))
                left_panel.addWidget(btn)
            main_hbox.addLayout(left_panel)

            # 中央畫布操作區
            center_panel = QVBoxLayout()
            top_actions = QHBoxLayout()
            btn_undo = QPushButton("復原 (Undo)")
            btn_undo.clicked.connect(lambda: (self.engine.undo(),self.refresh_canvas()))
            btn_redo = QPushButton("重做 (Redo)")
            btn_redo.clicked.connect(lambda: (self.engine.redo(),self.refresh_canvas()))
            btn_save_proj = QPushButton("儲存專案檔")
            btn_save_proj.clicked.connect(self._on_save_proj)
            btn_export = QPushButton("匯出影像 (另存新檔)")
            btn_export.clicked.connect(self._on_export)
            for b in [btn_undo, btn_redo, btn_save_proj, btn_export]:
                top_actions.addWidget(b)
            center_panel.addLayout(top_actions)
            transforms=QHBoxLayout()
            for label,name,fn in [('裁切','cropImage',self.start_crop),('向左旋轉','rotateLeft',lambda:self.transform_base(self.engine.rotate_image,-90)),('向右旋轉','rotateRight',lambda:self.transform_base(self.engine.rotate_image,90)),('水平翻轉','flipHorizontal',lambda:self.transform_base(self.engine.flip_image,True)),('垂直翻轉','flipVertical',lambda:self.transform_base(self.engine.flip_image,False))]:
                button=QPushButton(label);button.setObjectName(name);button.clicked.connect(fn);transforms.addWidget(button)
            transforms.addStretch(1);center_panel.addLayout(transforms)

            self.canvas_info = InteractiveCanvas(self)
            center_panel.addWidget(self.canvas_info,1)
            main_hbox.addLayout(center_panel, stretch=3)

            # 右側物件屬性及圖層
            right_panel = QVBoxLayout()
            right_panel.addWidget(QLabel("物件屬性與工程數值"))
            self.stroke_spin = QSpinBox()
            self.stroke_spin.setRange(1, 30)
            self.stroke_spin.setValue(3)
            self.dim_input = QLineEdit()
            self.dim_input.setPlaceholderText("手動輸入工程尺寸（如 120.5 mm）")
            btn_apply_dim = QPushButton("套用工程數值")
            btn_apply_dim.clicked.connect(self._on_apply_dim)

            right_panel.addWidget(QLabel("線條粗細："))
            right_panel.addWidget(self.stroke_spin)
            self.color_input=QLineEdit("#FF5A5F")
            right_panel.addWidget(self.color_input)
            style_button=QPushButton("套用顏色與線寬")
            style_button.clicked.connect(self.apply_style)
            right_panel.addWidget(style_button)
            right_panel.addWidget(self.dim_input)
            right_panel.addWidget(btn_apply_dim)

            self.width_spin = QDoubleSpinBox(); self.height_spin = QDoubleSpinBox()
            for label, spin in [("物件寬度 (px)", self.width_spin), ("物件高度 (px)", self.height_spin)]:
                spin.setRange(0.01, 100000); right_panel.addWidget(QLabel(label)); right_panel.addWidget(spin)
            self.resize_button = QPushButton("套用物件縮放")
            self.resize_button.clicked.connect(self.apply_resize); right_panel.addWidget(self.resize_button)
            right_panel.addWidget(QLabel("圖層清單"))
            self.layer_list = QListWidget()
            right_panel.addWidget(self.layer_list)
            self.layer_list.currentRowChanged.connect(self.select_layer)
            main_hbox.addLayout(right_panel, stretch=1)
            self.refresh_canvas()

        def transform_base(self,fn,*args):
            try:fn(*args)
            except (ValueError,OSError) as exc:
                QMessageBox.warning(self,'影像轉換',str(exc));return False
            self.engine.set_tool('select');self.canvas_info.setCursor(Qt.CursorShape.ArrowCursor);self.refresh_canvas();return True

        def start_crop(self):
            self.engine.set_tool('crop');self.canvas_info.setCursor(Qt.CursorShape.CrossCursor)
            self.canvas_info.setToolTip('拖曳選取裁切區域，放開滑鼠套用；可復原。')

        def refresh_canvas(self):
            self.canvas_info.refresh(); self.layer_list.blockSignals(True); self.layer_list.clear()
            for i,obj in enumerate(self.engine.objects):
                self.layer_list.addItem(f"{obj.obj_id} — {obj.tool}")
                if obj.obj_id==self.engine.selected_id:self.layer_list.setCurrentRow(i)
            self.layer_list.blockSignals(False)
            self.select_layer(self.layer_list.currentRow())

        def select_layer(self, row):
            valid = 0<=row<len(self.engine.objects)
            self.resize_button.setEnabled(False)
            if valid:
                obj=self.engine.objects[row];self.engine.selected_id=obj.obj_id
                self.stroke_spin.setValue(obj.stroke_width);self.color_input.setText(obj.color)
                self.dim_input.setText(obj.dimension_value)
                self.width_spin.setValue(abs(obj.width)); self.height_spin.setValue(abs(obj.height))
                self.resize_button.setEnabled(obj.width>0 and obj.height>0 and obj.tool not in ("text", "callout_number"))
            else:
                self.engine.selected_id = None

        def apply_resize(self):
            if self.engine.selected_id and self.resize_button.isEnabled():
                self.engine.resize_object(self.engine.selected_id,self.width_spin.value(),self.height_spin.value()); self.refresh_canvas()

        def apply_style(self):
            if self.engine.selected_id:
                try:self.engine.update_style(self.engine.selected_id,self.color_input.text().strip(),self.stroke_spin.value())
                except ValueError:return
                self.refresh_canvas()

        def _on_apply_dim(self) -> None:
            if self.engine.selected_id:
                self.engine.set_dimension_value(self.engine.selected_id, self.dim_input.text().strip()); self.refresh_canvas()

        def _on_save_proj(self) -> None:
            p, _ = QFileDialog.getSaveFileName(self, "儲存專案檔", "edit_project.pmproj.json", "專案檔 (*.json)")
            if p:
                self.engine.save_project(p)

        def _on_export(self) -> None:
            p, _ = QFileDialog.getSaveFileName(self, "匯出影像", "edited_output.png", "PNG (*.png);;JPG (*.jpg);;BMP (*.bmp)")
            if p:
                fmt = Path(p).suffix.lstrip(".") or "PNG"
                self.engine.export_image(p, fmt=fmt)


def create_editor_app(engine: Optional[ImageEditorEngine] = None) -> Tuple[QApplication, ImageEditorWindow]:
    if not HAS_PYSIDE6:
        raise RuntimeError("PySide6 未安裝，無法啟動影像編輯器視窗")
    app = QApplication.instance() or QApplication(sys.argv)
    win = ImageEditorWindow(engine=engine)
    return app, win
