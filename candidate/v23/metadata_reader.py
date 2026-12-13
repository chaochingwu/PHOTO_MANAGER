from __future__ import annotations

import re
import struct
import sys
import tempfile
import unittest
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image


UNKNOWN_DATE = "Unknown_Date"


@dataclass
class MediaMetadata:
    file_path: str
    file_name: str
    file_size_bytes: int
    media_category: str
    format_name: str
    capture_date: str
    width: Optional[int] = None
    height: Optional[int] = None
    orientation: Optional[int] = None
    camera_make: Optional[str] = None
    camera_model: Optional[str] = None
    lens_model: Optional[str] = None
    iso: Optional[int] = None
    aperture: Optional[str] = None
    shutter_speed: Optional[str] = None
    focal_length: Optional[str] = None
    gps: Optional[Dict[str, Any]] = None
    container_info: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _ratio_to_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    num = getattr(val, "numerator", None)
    den = getattr(val, "denominator", None)
    if num is not None and den is not None:
        if den == 0:
            return None
        return float(num) / float(den)
    if isinstance(val, tuple) and len(val) == 2 and val[1] != 0:
        return float(val[0]) / float(val[1])
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _is_plausible_date_string(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().rstrip("\x00").strip()
    if not cleaned:
        return None
    if cleaned.startswith("0000:00:00") or cleaned.startswith("1900:01:01"):
        return None
    if re.match(r"^\d{4}[-:]\d{2}[-:]\d{2}(\s+\d{2}:\d{2}(:\d{2})?)?$", cleaned):
        return cleaned
    return None


def _dms_to_decimal(dms: Any, ref: Any) -> Optional[float]:
    if not dms or len(dms) < 3:
        return None
    d = _ratio_to_float(dms[0])
    m = _ratio_to_float(dms[1])
    s = _ratio_to_float(dms[2])
    if d is None or m is None or s is None:
        return None
    deg = abs(d) + (abs(m) / 60.0) + (abs(s) / 3600.0)
    if isinstance(ref, str) and ref.strip().upper() in ("S", "W"):
        deg = -deg
    return round(deg, 6)


def _detect_heic_brands(file_path: Path) -> List[str]:
    brands: List[str] = []
    try:
        with open(file_path, "rb") as f:
            header = f.read(64)
        if len(header) >= 12 and header[4:8] == b"ftyp":
            major = header[8:12].decode("latin1", errors="ignore").strip()
            if major:
                brands.append(major)
            for off in range(16, min(len(header) - 4, 64), 4):
                b = header[off : off + 4].decode("latin1", errors="ignore").strip()
                if b and b not in brands and re.match(r"^[A-Za-z0-9]{3,4}$", b):
                    brands.append(b)
    except OSError:
        pass
    return brands


def _parse_video_container(file_path: Path, ext: str) -> Tuple[str, Optional[int], Optional[int], Dict[str, Any]]:
    size = file_path.stat().st_size
    info: Dict[str, Any] = {"size_bytes": size, "extension": ext}
    width: Optional[int] = None
    height: Optional[int] = None
    fmt_name = ext.lstrip(".").upper() or "VIDEO"

    try:
        with open(file_path, "rb") as f:
            head = f.read(128)
        if len(head) >= 12 and head[4:8] == b"ftyp":
            major_brand = head[8:12].decode("latin1", errors="ignore").strip("\x00 ")
            info["major_brand"] = major_brand
            fmt_name = "MOV" if (major_brand.startswith("qt") or ext == ".mov") else "MP4"
        elif head.startswith(b"RIFF") and b"AVI " in head[:16]:
            fmt_name = "AVI"
        elif head.startswith(b"\x1a\x45\xdf\xa3"):
            fmt_name = "MKV"
    except OSError:
        pass

    return fmt_name, width, height, info


def read_metadata(file_path: Path | str) -> MediaMetadata:
    p = Path(file_path)
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(f"找不到媒體檔案: {p}")

    stat_res = p.stat()
    file_size = stat_res.st_size
    ext = p.suffix.lower()

    video_exts = {".mov", ".mp4", ".m4v", ".avi", ".mkv"}
    if ext in video_exts:
        fmt_name, vw, vh, v_info = _parse_video_container(p, ext)
        return MediaMetadata(
            file_path=str(p.resolve()),
            file_name=p.name,
            file_size_bytes=file_size,
            media_category="video",
            format_name=fmt_name,
            capture_date=UNKNOWN_DATE,
            width=vw,
            height=vh,
            container_info=v_info,
        )

    heic_brands = _detect_heic_brands(p)
    detected_format = "UNKNOWN"
    width: Optional[int] = None
    height: Optional[int] = None
    orientation: Optional[int] = None
    camera_make: Optional[str] = None
    camera_model: Optional[str] = None
    lens_model: Optional[str] = None
    iso_val: Optional[int] = None
    aperture_str: Optional[str] = None
    shutter_str: Optional[str] = None
    focal_str: Optional[str] = None
    gps_data: Optional[Dict[str, Any]] = None
    chosen_date: str = UNKNOWN_DATE

    try:
        with Image.open(p) as img:
            pil_fmt = (img.format or "").upper()
            if pil_fmt in ("JPEG", "MPO"):
                detected_format = "JPEG"
            elif pil_fmt in ("HEIC", "HEIF") or ext in (".heic", ".heif") or any(
                b in ("heic", "heix", "hevc", "mif1") for b in heic_brands
            ):
                detected_format = "HEIC"
            elif pil_fmt == "PNG" or ext == ".png":
                detected_format = "PNG"
            elif pil_fmt in ("TIFF", "TIF") or ext in (".tif", ".tiff"):
                detected_format = "TIFF"
            elif pil_fmt:
                detected_format = pil_fmt

            width, height = img.size

            exif_obj = img.getexif() if hasattr(img, "getexif") else None
            if exif_obj:
                if 271 in exif_obj and isinstance(exif_obj[271], str):
                    camera_make = exif_obj[271].strip().rstrip("\x00") or None
                if 272 in exif_obj and isinstance(exif_obj[272], str):
                    camera_model = exif_obj[272].strip().rstrip("\x00") or None
                if 274 in exif_obj:
                    ori = _ratio_to_float(exif_obj[274])
                    if ori is not None:
                        orientation = int(ori)

                ifd0_dt = _is_plausible_date_string(exif_obj.get(306))

                sub_ifd: Dict[int, Any] = {}
                try:
                    sub_ifd = dict(exif_obj.get_ifd(34665))
                except Exception:
                    sub_ifd = {}

                dt_orig = _is_plausible_date_string(sub_ifd.get(36867))
                dt_digi = _is_plausible_date_string(sub_ifd.get(36868))
                chosen_date = dt_orig or dt_digi or ifd0_dt or UNKNOWN_DATE

                if 42036 in sub_ifd and isinstance(sub_ifd[42036], str):
                    lens_model = sub_ifd[42036].strip().rstrip("\x00") or None

                if 34855 in sub_ifd:
                    iso_f = _ratio_to_float(sub_ifd[34855])
                    if iso_f is not None:
                        iso_val = int(iso_f)

                if 33437 in sub_ifd:
                    f_num = _ratio_to_float(sub_ifd[33437])
                    if f_num is not None and f_num > 0:
                        aperture_str = f"f/{f_num:.1f}"

                if 33434 in sub_ifd:
                    exp_t = _ratio_to_float(sub_ifd[33434])
                    if exp_t is not None and exp_t > 0:
                        if exp_t < 1.0:
                            denom = max(1, int(round(1.0 / exp_t)))
                            shutter_str = f"1/{denom}s"
                        else:
                            shutter_str = f"{exp_t:.2f}s"

                if 37386 in sub_ifd:
                    fl = _ratio_to_float(sub_ifd[37386])
                    if fl is not None and fl > 0:
                        focal_str = f"{fl:.1f}mm"

                try:
                    gps_ifd = dict(exif_obj.get_ifd(34853))
                    if gps_ifd:
                        lat = _dms_to_decimal(gps_ifd.get(2), gps_ifd.get(1))
                        lon = _dms_to_decimal(gps_ifd.get(4), gps_ifd.get(3))
                        if lat is not None and lon is not None:
                            gps_data = {
                                "latitude": lat,
                                "longitude": lon,
                                "latitude_ref": gps_ifd.get(1),
                                "longitude_ref": gps_ifd.get(3),
                            }
                except Exception:
                    gps_data = None
    except Exception:
        if ext in (".jpg", ".jpeg"):
            detected_format = "JPEG"
        elif ext in (".heic", ".heif"):
            detected_format = "HEIC"
        elif ext == ".png":
            detected_format = "PNG"
        elif ext in (".tif", ".tiff"):
            detected_format = "TIFF"

    return MediaMetadata(
        file_path=str(p.resolve()),
        file_name=p.name,
        file_size_bytes=file_size,
        media_category="image",
        format_name=detected_format,
        capture_date=chosen_date,
        width=width,
        height=height,
        orientation=orientation,
        camera_make=camera_make,
        camera_model=camera_model,
        lens_model=lens_model,
        iso=iso_val,
        aperture=aperture_str,
        shutter_speed=shutter_str,
        focal_length=focal_str,
        gps=gps_data,
    )


class TestMetadataReader(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="pm_meta_test_")
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_01_jpeg_png_tiff_heic_format_recognition_and_read_only(self) -> None:
        jpg_path = self.root / "sample.jpg"
        Image.new("RGB", (80, 60), color=(200, 100, 50)).save(jpg_path, format="JPEG")
        jpg_before = jpg_path.read_bytes()
        m_jpg = read_metadata(jpg_path)
        self.assertEqual(m_jpg.format_name, "JPEG")
        self.assertEqual((m_jpg.width, m_jpg.height), (80, 60))
        self.assertEqual(m_jpg.capture_date, UNKNOWN_DATE)
        self.assertEqual(jpg_path.read_bytes(), jpg_before)

        png_path = self.root / "sample.png"
        Image.new("RGBA", (40, 30), color=(10, 20, 30, 255)).save(png_path, format="PNG")
        m_png = read_metadata(png_path)
        self.assertEqual(m_png.format_name, "PNG")
        self.assertEqual((m_png.width, m_png.height), (40, 30))

        tif_path = self.root / "sample.tiff"
        Image.new("RGB", (50, 50), color=(70, 80, 90)).save(tif_path, format="TIFF")
        m_tif = read_metadata(tif_path)
        self.assertEqual(m_tif.format_name, "TIFF")
        self.assertEqual((m_tif.width, m_tif.height), (50, 50))

        heic_path = self.root / "sample.heic"
        ftyp_box = struct.pack(">I4s4sI4s4s", 24, b"ftyp", b"heic", 0, b"heic", b"mif1")
        heic_path.write_bytes(ftyp_box + b"\x00" * 32)
        m_heic = read_metadata(heic_path)
        self.assertEqual(m_heic.format_name, "HEIC")

    def test_02_video_container_metadata(self) -> None:
        mov_path = self.root / "clip.mov"
        mov_ftyp = struct.pack(">I4s4sI", 16, b"ftyp", b"qt  ", 0)
        mov_path.write_bytes(mov_ftyp + b"\x00" * 32)
        m_mov = read_metadata(mov_path)
        self.assertEqual(m_mov.media_category, "video")
        self.assertEqual(m_mov.format_name, "MOV")
        self.assertEqual(m_mov.capture_date, UNKNOWN_DATE)

    def test_03_missing_or_invalid_date_returns_unknown_date(self) -> None:
        raw_bin = self.root / "corrupt_photo.jpg"
        raw_bin.write_bytes(b"BROKEN_BYTES_WITHOUT_EXIF")
        meta = read_metadata(raw_bin)
        self.assertEqual(meta.capture_date, UNKNOWN_DATE)
        self.assertGreater(meta.file_size_bytes, 0)


if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
