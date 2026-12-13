"""
PHOTO_MANAGER V2.3 — T007 匯入與匯出 (import_export.py)
"""

from __future__ import annotations

import difflib
from itertools import groupby
from datetime import datetime
from dataclasses import dataclass
from takeout import TakeoutWorkspace, safe_relative, reject_links, media_groups, reserve_media_targets
from safe_file_engine import compute_sha256, SafetyError
import os
import re
import shutil
import struct
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import ExifTags, Image

from safe_file_engine import SafeFileEngine


TIFF_BIG_ENDIAN = b"MM"
TIFF_LITTLE_ENDIAN = b"II"
TIFF_MAGIC = 42

TAG_IMAGE_DESCRIPTION = 0x010E
TAG_MAKE = 0x010F
TAG_MODEL = 0x0110
TAG_DATETIME = 0x0132
TAG_SOFTWARE = 0x0131
TAG_EXIF_IFD = 0x8769
TAG_GPS_IFD = 0x8825

EXIF_TAG_DATETIME_ORIGINAL = 0x9003
EXIF_TAG_DATETIME_DIGITIZED = 0x9004

GPS_TAG_LATITUDE_REF = 1
GPS_TAG_LATITUDE = 2
GPS_TAG_LONGITUDE_REF = 3
GPS_TAG_LONGITUDE = 4

TYPE_BYTE = 1
TYPE_ASCII = 2
TYPE_SHORT = 3
TYPE_LONG = 4
TYPE_RATIONAL = 5


def pack_ifd_entry(tag: int, dtype: int, count: int, value_or_offset: int) -> bytes:
    """建立標準 12-byte TIFF/EXIF IFD Entry。"""
    entry = struct.pack(
        ">HHII", tag & 0xFFFF, dtype & 0xFFFF, count & 0xFFFFFFFF, value_or_offset & 0xFFFFFFFF
    )
    assert len(entry) == 12, f"IFD entry 必須為 12 bytes，實際為 {len(entry)} bytes"
    return entry


def _encode_ascii(text: str) -> bytes:
    raw = text.encode("ascii", errors="replace")
    if not raw.endswith(b"\x00"):
        raw += b"\x00"
    return raw


def _encode_rational_pair(num: int, den: int) -> bytes:
    return struct.pack(">II", int(num) & 0xFFFFFFFF, max(1, int(den)) & 0xFFFFFFFF)


def _deg_to_dms_rationals(deg: float) -> bytes:
    val = abs(float(deg))
    d = int(val)
    rem_min = (val - d) * 60.0
    m = int(rem_min)
    s = round((rem_min - m) * 10000.0)
    if s >= 600000:
        s -= 600000
        m += 1
    if m >= 60:
        m -= 60
        d += 1
    return (
        _encode_rational_pair(d, 1)
        + _encode_rational_pair(m, 1)
        + _encode_rational_pair(s, 10000)
    )


def build_exif_tiff_payload(
    make: Optional[str] = None,
    model: Optional[str] = None,
    datetime_original: Optional[str] = None,
    software: Optional[str] = None,
    gps_coords: Optional[Tuple[float, float]] = None,
) -> bytes:
    """建構標準 Big-Endian TIFF EXIF payload，GPS 透過 IFD0 GPSInfo (34853) 指標指向獨立 GPS IFD。"""
    ifd0_offset = 8
    ifd0_items: List[Tuple[int, int, int, bytes]] = []
    if make:
        b = _encode_ascii(make)
        ifd0_items.append((TAG_MAKE, TYPE_ASCII, len(b), b))
    if model:
        b = _encode_ascii(model)
        ifd0_items.append((TAG_MODEL, TYPE_ASCII, len(b), b))
    if datetime_original:
        b = _encode_ascii(datetime_original)
        ifd0_items.append((TAG_DATETIME, TYPE_ASCII, len(b), b))
    if software:
        b = _encode_ascii(software)
        ifd0_items.append((TAG_SOFTWARE, TYPE_ASCII, len(b), b))

    has_exif_sub = bool(datetime_original)
    if has_exif_sub:
        ifd0_items.append((TAG_EXIF_IFD, TYPE_LONG, 1, struct.pack(">I", 0)))

    if gps_coords is not None:
        ifd0_items.append((TAG_GPS_IFD, TYPE_LONG, 1, struct.pack(">I", 0)))

    ifd0_items.sort(key=lambda item: item[0])
    exif_ifd_entry_idx = next((i for i, it in enumerate(ifd0_items) if it[0] == TAG_EXIF_IFD), None)
    gps_ifd_entry_idx = next((i for i, it in enumerate(ifd0_items) if it[0] == TAG_GPS_IFD), None)

    ifd0_size = 2 + 12 * len(ifd0_items) + 4
    cursor = ifd0_offset + ifd0_size

    ifd0_entries_bytes = bytearray()
    ifd0_extra_bytes = bytearray()

    for idx, (tag, dtype, count, raw_val) in enumerate(ifd0_items):
        if idx == exif_ifd_entry_idx or idx == gps_ifd_entry_idx:
            ifd0_entries_bytes.extend(pack_ifd_entry(tag, dtype, count, 0))
            continue

        if len(raw_val) <= 4:
            val_field = struct.unpack(">I", raw_val.ljust(4, b"\x00"))[0]
            ifd0_entries_bytes.extend(pack_ifd_entry(tag, dtype, count, val_field))
        else:
            ifd0_entries_bytes.extend(pack_ifd_entry(tag, dtype, count, cursor))
            ifd0_extra_bytes.extend(raw_val)
            cursor += len(raw_val)

    exif_sub_blob = b""
    exif_sub_offset: Optional[int] = None
    if has_exif_sub and datetime_original:
        exif_sub_offset = cursor
        dt_bytes = _encode_ascii(datetime_original)
        exif_items: List[Tuple[int, int, int, bytes]] = [
            (EXIF_TAG_DATETIME_ORIGINAL, TYPE_ASCII, len(dt_bytes), dt_bytes),
            (EXIF_TAG_DATETIME_DIGITIZED, TYPE_ASCII, len(dt_bytes), dt_bytes),
        ]
        exif_items.sort(key=lambda x: x[0])
        sub_size = 2 + 12 * len(exif_items) + 4
        sub_cursor = exif_sub_offset + sub_size
        sub_entries = bytearray()
        sub_extra = bytearray()
        for tag, dtype, count, raw_val in exif_items:
            if len(raw_val) <= 4:
                val_field = struct.unpack(">I", raw_val.ljust(4, b"\x00"))[0]
                sub_entries.extend(pack_ifd_entry(tag, dtype, count, val_field))
            else:
                sub_entries.extend(pack_ifd_entry(tag, dtype, count, sub_cursor))
                sub_extra.extend(raw_val)
                sub_cursor += len(raw_val)
        exif_sub_blob = (
            struct.pack(">H", len(exif_items))
            + bytes(sub_entries)
            + struct.pack(">I", 0)
            + bytes(sub_extra)
        )
        cursor = sub_cursor

    gps_sub_blob = b""
    gps_sub_offset: Optional[int] = None
    if gps_coords is not None:
        lat, lon = gps_coords
        gps_sub_offset = cursor
        lat_ref = b"N\x00" if lat >= 0 else b"S\x00"
        lon_ref = b"E\x00" if lon >= 0 else b"W\x00"
        lat_dms = _deg_to_dms_rationals(lat)
        lon_dms = _deg_to_dms_rationals(lon)

        gps_items: List[Tuple[int, int, int, bytes]] = [
            (GPS_TAG_LATITUDE_REF, TYPE_ASCII, 2, lat_ref),
            (GPS_TAG_LATITUDE, TYPE_RATIONAL, 3, lat_dms),
            (GPS_TAG_LONGITUDE_REF, TYPE_ASCII, 2, lon_ref),
            (GPS_TAG_LONGITUDE, TYPE_RATIONAL, 3, lon_dms),
        ]
        gps_items.sort(key=lambda x: x[0])
        gps_size = 2 + 12 * len(gps_items) + 4
        gps_cursor = gps_sub_offset + gps_size
        gps_entries = bytearray()
        gps_extra = bytearray()
        for tag, dtype, count, raw_val in gps_items:
            if len(raw_val) <= 4:
                val_field = struct.unpack(">I", raw_val.ljust(4, b"\x00"))[0]
                gps_entries.extend(pack_ifd_entry(tag, dtype, count, val_field))
            else:
                gps_entries.extend(pack_ifd_entry(tag, dtype, count, gps_cursor))
                gps_extra.extend(raw_val)
                gps_cursor += len(raw_val)
        gps_sub_blob = (
            struct.pack(">H", len(gps_items))
            + bytes(gps_entries)
            + struct.pack(">I", 0)
            + bytes(gps_extra)
        )
        cursor = gps_cursor

    if exif_ifd_entry_idx is not None and exif_sub_offset is not None:
        start = exif_ifd_entry_idx * 12
        ifd0_entries_bytes[start : start + 12] = pack_ifd_entry(
            TAG_EXIF_IFD, TYPE_LONG, 1, exif_sub_offset
        )

    if gps_ifd_entry_idx is not None and gps_sub_offset is not None:
        start = gps_ifd_entry_idx * 12
        ifd0_entries_bytes[start : start + 12] = pack_ifd_entry(
            TAG_GPS_IFD, TYPE_LONG, 1, gps_sub_offset
        )

    header = TIFF_BIG_ENDIAN + struct.pack(">HI", TIFF_MAGIC, ifd0_offset)
    ifd0_block = (
        struct.pack(">H", len(ifd0_items))
        + bytes(ifd0_entries_bytes)
        + struct.pack(">I", 0)
        + bytes(ifd0_extra_bytes)
    )
    return header + ifd0_block + exif_sub_blob + gps_sub_blob


def build_jpeg_with_exif(
    output_path: Path,
    size: Tuple[int, int] = (64, 48),
    color: Tuple[int, int, int] = (120, 180, 220),
    make: Optional[str] = "PhotoCam",
    model: Optional[str] = "PM-V2",
    datetime_original: Optional[str] = "2026:11:15 10:30:00",
    gps_coords: Optional[Tuple[float, float]] = (24.8387, 121.0177),
    quality: int = 90,
) -> Path:
    """建立包含合法標準 EXIF APP1 區段與 JPEG 壓縮資料的測試/範例 JPEG 檔。"""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, color=color)
    tiff_payload = build_exif_tiff_payload(
        make=make,
        model=model,
        datetime_original=datetime_original,
        software="PHOTO_MANAGER V2.3",
        gps_coords=gps_coords,
    )
    app1_exif = b"Exif\x00\x00" + tiff_payload
    img.save(output_path, format="JPEG", quality=quality, exif=app1_exif)
    return output_path


def verify_exif_with_pillow(image_path: Path) -> Dict[str, Any]:
    """使用 Pillow 獨立讀取器驗證影像 EXIF 結構。"""
    path = Path(image_path)
    with Image.open(path) as img:
        img_format = img.format
        img_size = img.size
        raw_exif_bytes = img.info.get("exif", b"")
        exif_obj = img.getexif()

        ifd0_dict: Dict[str, Any] = {}
        for tag_id, val in exif_obj.items():
            tag_name = ExifTags.TAGS.get(tag_id, str(tag_id))
            ifd0_dict[tag_name] = val

        exif_sub_dict: Dict[str, Any] = {}
        try:
            sub_ifd = exif_obj.get_ifd(TAG_EXIF_IFD)
            for tag_id, val in sub_ifd.items():
                tag_name = ExifTags.GPSTAGS.get(tag_id) or ExifTags.TAGS.get(tag_id, str(tag_id))
                exif_sub_dict[tag_name] = val
        except Exception:
            pass

        gps_dict: Dict[str, Any] = {}
        has_gps_pointer = TAG_GPS_IFD in exif_obj
        if has_gps_pointer:
            try:
                gps_ifd = exif_obj.get_ifd(TAG_GPS_IFD)
                for g_tag, g_val in gps_ifd.items():
                    g_name = ExifTags.GPSTAGS.get(g_tag, str(g_tag))
                    gps_dict[g_name] = g_val
            except Exception:
                pass

        return {
            "format": img_format,
            "size": img_size,
            "has_exif": len(exif_obj) > 0 or len(exif_sub_dict) > 0 or len(gps_dict) > 0,
            "has_gps_pointer_in_ifd0": has_gps_pointer,
            "exif_bytes_len": len(raw_exif_bytes),
            "ifd0": ifd0_dict,
            "exif_sub": exif_sub_dict,
            "gps": gps_dict,
        }


def read_exif_date(image_path: Path) -> Optional[str]:
    """讀取影像 EXIF 拍攝日期。"""
    path = Path(image_path)
    if not path.exists() or not path.is_file():
        return None
    try:
        with Image.open(path) as img:
            exif_obj = img.getexif()
            if not exif_obj:
                return None
            try:
                sub_ifd = exif_obj.get_ifd(TAG_EXIF_IFD)
                for dt_tag in (EXIF_TAG_DATETIME_ORIGINAL, EXIF_TAG_DATETIME_DIGITIZED):
                    val = sub_ifd.get(dt_tag)
                    if isinstance(val, str) and val.strip():
                        return val.strip().rstrip("\x00")
            except Exception:
                pass
            dt_ifd0 = exif_obj.get(TAG_DATETIME)
            if isinstance(dt_ifd0, str) and dt_ifd0.strip():
                return dt_ifd0.strip().rstrip("\x00")
    except Exception:
        return None
    return None


def _normalize_stem_for_matching(name: str) -> str:
    stem = Path(name).stem.lower()
    stem = re.sub(r"[\s\-_]+", "_", stem)
    stem = re.sub(r"[^a-z0-9_\u4e00-\u9fff]", "", stem)
    return stem.strip("_")


def match_json_sidecars(
    media_files: List[Path],
    json_files: List[Path],
    cutoff: float = 0.72,
) -> Dict[str, Optional[Path]]:
    """修正後的 JSON 側車模糊配對邏輯。"""
    candidates: List[Tuple[float, str, str, Path]] = []
    for m in media_files:
        m_key = str(m.resolve())
        exact_1 = m.name.lower()
        exact_2 = m.stem.lower()
        norm_stem = _normalize_stem_for_matching(m.name)

        for j in json_files:
            j_stem_raw = j.stem
            j_inner_stem = Path(j_stem_raw).stem.lower()
            j_exact = j_stem_raw.lower()
            j_norm = _normalize_stem_for_matching(
                j_inner_stem if "." in j_stem_raw else j_stem_raw
            )

            score = 0.0
            if j_exact == exact_1 or j_exact == exact_2 or j_inner_stem == exact_2:
                score = 1.0
            elif norm_stem and j_norm and norm_stem == j_norm:
                score = 0.95
            elif norm_stem and j_norm and len(norm_stem) >= 3 and len(j_norm) >= 3:
                ratio = difflib.SequenceMatcher(None, norm_stem, j_norm).ratio()
                common_prefix = len(os.path.commonprefix([norm_stem, j_norm]))
                if ratio >= 0.85 or (ratio >= cutoff and common_prefix >= 3):
                    score = ratio

            if score >= cutoff:
                candidates.append((score, m_key, str(j.resolve()), j))

    candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
    matched_media: Dict[str, Path] = {}
    used_json: set[str] = set()

    for _, m_key, j_key, j_path in candidates:
        if m_key in matched_media or j_key in used_json:
            continue
        matched_media[m_key] = j_path
        used_json.add(j_key)

    return {str(m.resolve()): matched_media.get(str(m.resolve())) for m in media_files}


def pair_live_photos(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Live Photo 配對：依 `(source_group, normalized_stem)` 配對，避免不同來源資料夾同名照片錯配。"""
    video_exts = {".mov", ".mp4", ".m4v"}
    photo_exts = {".jpg", ".jpeg", ".heic", ".heif", ".png"}

    buckets: Dict[Tuple[str, str], Dict[str, List[Dict[str, Any]]]] = {}
    for raw in items:
        p = Path(raw["path"])
        source_group = str(raw.get("source_group") or raw.get("source_root") or p.parent.resolve())
        stem_key = _normalize_stem_for_matching(p.name)
        mtype = raw.get("media_type")
        if not mtype:
            ext = p.suffix.lower()
            if ext in video_exts:
                mtype = "video"
            elif ext in photo_exts:
                mtype = "photo"
            else:
                mtype = "other"

        enriched = dict(raw)
        enriched["path"] = p
        enriched["source_group"] = source_group
        enriched["media_type"] = mtype

        bucket = buckets.setdefault((source_group, stem_key), {"photo": [], "video": []})
        if mtype in ("photo", "video"):
            bucket[mtype].append(enriched)

    paired_results: List[Dict[str, Any]] = []
    for (source_group, stem_key), group_lists in buckets.items():
        pair_count = min(len(group_lists["photo"]), len(group_lists["video"]))
        for i in range(pair_count):
            paired_results.append(
                {
                    "source_group": source_group,
                    "stem": stem_key,
                    "photo": group_lists["photo"][i]["path"],
                    "video": group_lists["video"][i]["path"],
                    "is_live_photo": True,
                }
            )
    return paired_results


class StagingWorkspace:
    """統一所有權與 close() 行為的暫存工作區。"""

    def __init__(
        self,
        workspace_dir: Optional[Path] = None,
        prefix: str = "pm_staging_",
        owns_dir: Optional[bool] = None,
    ):
        if workspace_dir is not None:
            self.root = Path(workspace_dir)
            self.root.mkdir(parents=True, exist_ok=True)
            self._owns_dir = False if owns_dir is None else bool(owns_dir)
        else:
            self.root = Path(tempfile.mkdtemp(prefix=prefix))
            self._owns_dir = True if owns_dir is None else bool(owns_dir)
        self._closed = False

    @property
    def is_closed(self) -> bool:
        return self._closed

    @property
    def owns_dir(self) -> bool:
        return self._owns_dir

    def stage_file(self, source: Path, target_rel_name: Optional[str] = None) -> Path:
        if self._closed:
            raise RuntimeError("StagingWorkspace 已關閉，無法寫入暫存檔案")
        src = Path(source)
        rel = target_rel_name or src.name
        dest = self.root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(src), str(dest))
        return dest

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._owns_dir and self.root.exists():
            shutil.rmtree(self.root, ignore_errors=True)

    def __enter__(self) -> "StagingWorkspace":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()


NamingCallback = Callable[[Path, int, Optional[str]], str]


def default_naming_rule(source_path: Path, index: int, exif_date: Optional[str]) -> str:
    ext = source_path.suffix.upper() if source_path.suffix.lower() in ('.jpg','.jpeg') else source_path.suffix.lower()
    try:
        day=datetime.strptime((exif_date or '')[:10], '%Y:%m:%d').strftime('%Y-%m-%d')
        return f'{day[:4]}/{day}/{day}_{index+1:03d}{ext}'
    except ValueError:
        return f'Unknown_Date/Unknown_Date_{index+1:03d}{ext}'

@dataclass(frozen=True)
class ImportAction:
    source: Path
    dest: Path
    sha256: str
    size: int
    captured: Optional[str]
    gps: Optional[Tuple[float,float]] = None
    warning: str = ''
    sidecar_captured: Optional[str] = None

def import_groups(plan):
    """Adjacent actions sharing a reserved stem are published together."""
    for _, rows in groupby(plan, lambda a: (a.dest.parent, a.dest.stem.casefold())):
        yield tuple(rows)


def find_existing_imports(plan, root, *, cancel=None, progress=None):
    # Lazy hash indexes are built once per requested size/extension.
    # Keep traversal order, exact content comparison, and pair locality.
    root=reject_links(root)
    wanted={(a.size,a.dest.suffix.lower()) for a in plan}
    candidates={};indexes={};matched={}
    def check():
        if cancel is not None and cancel.is_set():raise SafetyError('匯入比對已取消')
    def walk_error(exc):raise exc
    for parent,dirs,files in os.walk(root,followlinks=False,onerror=walk_error):
        check()
        for name in dirs[:]:
            try:reject_links(Path(parent)/name)
            except SafetyError:dirs.remove(name)
        for name in files:
            check();p=Path(parent)/name
            try:reject_links(p)
            except SafetyError:continue
            if not p.is_file():continue
            key=(p.stat().st_size,p.suffix.lower())
            if key in wanted:candidates.setdefault(key,[]).append(p)
    def index_for(action):
        key=(action.size,action.dest.suffix.lower())
        if key not in indexes:
            by_digest={};by_pair={}
            for p in candidates.get(key,()):
                check()
                digest=compute_sha256(p,cancel=cancel)
                check()
                by_digest.setdefault(digest,[]).append(p)
                by_pair.setdefault((digest,p.parent,p.stem.casefold()),p)
            indexes[key]=(by_digest,by_pair)
        return indexes[key]
    done=0
    for group in import_groups(plan):
        check();first=group[0]
        for p in index_for(first)[0].get(first.sha256,()):
            check();hits=[p]
            for action in group[1:]:
                check()
                q=index_for(action)[1].get((action.sha256,p.parent,p.stem.casefold()))
                if q is None:break
                hits.append(q)
            if len(hits)==len(group):
                matched.update((a.source,q) for a,q in zip(group,hits));break
        done+=len(group)
        if progress:progress('重複比對',done,len(plan),first.source.name)
    check()
    return matched


def verify_existing_imports(plan, matched, root, cancel=None):
    """Recheck skipped copies before trusting the preview; fail closed on changes."""
    root=reject_links(root)
    for a in plan:
        if cancel is not None and cancel.is_set():raise SafetyError('匯入已取消')
        if a.source not in matched:continue
        p=reject_links(matched[a.source])
        if not p.is_relative_to(root) or not p.is_file() or p.stat().st_size!=a.size or compute_sha256(p,cancel=cancel)!=a.sha256:
            raise SafetyError('已存在的照片在預覽後變更，請重新比對')


class ImportExportManager:
    """Preview first; immutable copy plan; preserve original bytes and never delete sources."""
    def __init__(self, library_dir: Path, safe_engine: SafeFileEngine, naming_callback=None):
        self.library_dir = reject_links(library_dir)
        self.engine = safe_engine
        self.naming_callback = naming_callback or default_naming_rule

    def preview_import(self, source_files, *, target_root=None, naming_callback=None, metadata=None, source_groups=None, cancel=None, progress=None, staged_hashes=None, read_dates=True, native_publish=False):
        root=reject_links(target_root if target_root is not None else self.library_dir)
        namer=naming_callback or self.naming_callback
        metadata=metadata or {}; source_groups=source_groups or {}
        sources=[]
        for p in dict.fromkeys(source_files):
            if cancel is not None and cancel.is_set():raise SafetyError("匯入規劃已取消")
            sources.append(reject_links(p))
        sources=list(dict.fromkeys(sources))
        for src in sources:
            if not src.is_file(): raise FileNotFoundError(src)
            if src.is_relative_to(root): raise SafetyError('Source inside destination tree')
        actions=[]; reserved=set()
        for i,group in enumerate(media_groups(sources, source_groups)):
            if cancel is not None and cancel.is_set():raise SafetyError("匯入規劃已取消")
            first=group[0]; first_meta=metadata.get(first)
            date=(first_meta.captured if first_meta else None) or (read_exif_date(first) if read_dates else None)
            raw=namer(first,i,date)
            rel=safe_relative(raw if Path(raw).suffix else raw+first.suffix)
            def candidates(stem):
                return [(src,root/rel.parent/(stem+(rel.suffix if src==first else (src.suffix if not read_dates else src.suffix.lower())))) for src in group]
            for src,dest in reserve_media_targets(rel.stem,candidates,reserved):
                reject_links(dest)
                if not dest.resolve().is_relative_to(root.resolve()): raise SafetyError('Target escaped root')
                meta=metadata.get(src)
                actions.append(ImportAction(src,dest,staged_hashes[src] if staged_hashes is not None else compute_sha256(src,cancel=cancel),src.stat().st_size,date,meta.gps if meta else None,meta.warning if meta else '',meta.captured if meta else None))
                if progress:progress("匯入規劃",len(actions),len(sources),src.name)
        if cancel is not None and cancel.is_set():raise SafetyError("匯入規劃已取消")
        ancestor=root
        while not ancestor.exists(): ancestor=ancestor.parent
        if not native_publish and sum(a.size for a in actions)>shutil.disk_usage(ancestor).free: raise SafetyError('Insufficient destination space')
        return tuple(actions)

    def execute_import(self, plan, *, target_root=None, restore_metadata=False, cancel=None, progress=None):
        root=reject_links(target_root if target_root is not None else self.library_dir)
        # Revalidate every action before first write. A later race is blocked by engine.
        reserved=set()
        for i,a in enumerate(plan):
            if progress:progress("匯入驗證",i,len(plan),a.source.name)
            if cancel is not None and cancel.is_set():raise SafetyError('匯入已取消')
            reject_links(a.source); reject_links(a.dest)
            if not a.dest.resolve().is_relative_to(root.resolve()) or a.source.resolve().is_relative_to(root.resolve()): raise SafetyError('Plan path out of scope')
            key=str(a.dest).casefold()
            if key in reserved or a.dest.exists() or a.dest.is_symlink(): raise SafetyError('Destination conflict after preview')
            reserved.add(key)
            if not a.source.is_file() or compute_sha256(a.source,cancel=cancel)!=a.sha256: raise SafetyError('Source changed after preview')
        ancestor=root
        while not ancestor.exists(): ancestor=ancestor.parent
        if sum(a.size for a in plan)>shutil.disk_usage(ancestor).free: raise SafetyError('Insufficient destination space')
        results=[]
        last_group=None
        for a in plan:
            group=(a.dest.parent,a.dest.stem.casefold())
            if group!=last_group and cancel is not None and cancel.is_set():raise SafetyError('匯入已取消，已完成的檔案保留')
            last_group=group
            metadata_note=''
            if restore_metadata and a.source.suffix.lower() in ('.jpg','.jpeg') and (a.sidecar_captured or a.gps):
                from jpeg_metadata import publish_edit
                op=publish_edit(a.source,a.dest,self.engine,captured=a.sidecar_captured,gps=a.gps,expected_sha=a.sha256,missing_only=True)
            else:
                op=self.engine.safe_copy_or_overwrite(a.source,a.dest,allow_overwrite=False,expected_source_sha256=a.sha256)
                if restore_metadata and (a.sidecar_captured or a.gps):metadata_note='非 JPEG：未回寫 metadata'

            summary={}
            if a.dest.suffix.lower() in ('.jpg','.jpeg','.tif','.tiff'):
                try: summary=verify_exif_with_pillow(a.dest)
                except (OSError,ValueError): pass
            results.append(dict(source=str(a.source),dest=str(a.dest),exif_date=a.captured,sha256=op['sha256'],backup_id=op.get('backup_id'),exif_verified=summary,takeout_gps=a.gps,warning='; '.join(x for x in (a.warning,metadata_note) if x),metadata_changed=op.get('metadata_changed',False),original_sha256=a.sha256,captured_written=op.get('captured_written'),gps_written=op.get('gps_written')))
            if progress:progress('安全匯入',len(results),len(plan),a.dest.name)
        return results

    def import_files(self, source_files, allow_overwrite=False, naming_callback=None):
        if allow_overwrite: raise SafetyError('Import overwrite disabled; use unique naming')
        return self.execute_import(self.preview_import(source_files,naming_callback=naming_callback))

    def export_selected(self, selected_files, export_dir, allow_overwrite=False, naming_callback=None):
        if allow_overwrite: raise SafetyError('Export overwrite disabled; use unique naming')
        plan=self.preview_import(selected_files,target_root=export_dir,naming_callback=naming_callback)
        results=self.execute_import(plan,target_root=export_dir)
        for row in results: row['exported_to']=row['dest']
        return results

    def import_takeout(self, archives, *, timezone=None, naming_callback=None, restore_metadata=False):
        kwargs={} if timezone is None else {'timezone':timezone}
        with TakeoutWorkspace(archives,**kwargs) as ws:
            meta={i.path:i for i in ws.items}
            groups={i.path:str(Path(i.logical_path).parent) for i in ws.items}
            return self.execute_import(self.preview_import(meta,naming_callback=naming_callback,metadata=meta,source_groups=groups),restore_metadata=restore_metadata)
