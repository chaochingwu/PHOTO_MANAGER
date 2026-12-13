from __future__ import annotations

import hashlib
import json
import os
import random
import shutil
import sys
import tempfile
import time
import tracemalloc
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from PIL import Image


@dataclass
class StressDatasetSummary:
    target_count: int
    created_files: int
    duplicate_exact_count: int
    same_name_diff_content_count: int
    corrupted_count: int
    chinese_and_long_name_count: int
    max_depth: int
    generation_seconds: float


@dataclass
class StressBenchmarkReport:
    scale: int
    temp_root: str
    dataset_summary: Dict[str, Any]
    scan_seconds: float
    process_seconds: float
    files_per_second: float
    total_bytes_scanned: int
    throughput_mb_per_second: float
    current_memory_mb: float
    peak_memory_mb: float
    tracemalloc_peak_mb: float
    status: str


def _get_process_memory_mb() -> Tuple[float, float]:
    current_mb = 0.0
    peak_mb = 0.0
    try:
        status_path = Path("/proc/self/status")
        if status_path.exists():
            for line in status_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("VmRSS:"):
                    current_mb = float(line.split()[1]) / 1024.0
                elif line.startswith("VmHWM:"):
                    peak_mb = float(line.split()[1]) / 1024.0
    except Exception:
        pass

    try:
        import resource

        ru = resource.getrusage(resource.RUSAGE_SELF)
        max_rss_mb = float(ru.ru_maxrss) / 1024.0
        if max_rss_mb > peak_mb:
            peak_mb = max_rss_mb
        if current_mb <= 0.0:
            current_mb = max_rss_mb
    except Exception:
        pass

    return round(current_mb, 3), round(peak_mb, 3)


def _write_minimal_jpeg(
    target: Path,
    size_px: Tuple[int, int] = (16, 16),
    color: Tuple[int, int, int] = (100, 150, 200),
) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size_px, color=color)
    img.save(target, format="JPEG", quality=75)


def _pad_to_size(file_path: Path, target_size: int, seed: int) -> None:
    current = file_path.stat().st_size
    if target_size <= current:
        return
    rem = target_size - current
    rng = random.Random(seed)
    chunk_size = min(rem, 65536)
    block = rng.randbytes(chunk_size)
    with open(file_path, "ab") as f:
        while rem > 0:
            take = min(rem, len(block))
            f.write(block[:take])
            rem -= take


def _truncate_utf8_bytes(text: str, max_bytes: int) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode("utf-8", errors="ignore")


def _build_filename(index: int, is_chinese_long: bool) -> str:
    if is_chinese_long:
        prefix = f"相簿_{index:06d}_"
        filler = "中文長檔名_" * 6
        stem = _truncate_utf8_bytes(prefix + filler, 96)
        return f"{stem}.jpg"
    return f"IMG_{index:06d}.jpg"


def generate_stress_dataset(
    root_dir: Path,
    count: int,
    max_depth: int = 4,
    seed: int = 20261202,
) -> StressDatasetSummary:
    if count <= 0:
        raise ValueError("count 必須大於 0")
    if max_depth < 1:
        raise ValueError("max_depth 必須至少為 1")

    root_path = Path(root_dir)
    root_path.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()

    subfolders: List[Path] = [root_path]
    folder_pool_size = min(max(8, count // 25), 250)
    for f_idx in range(folder_pool_size):
        depth = (f_idx % max_depth) + 1
        parts = [f"lvl{d}_{((f_idx + d * 7) % 12):02d}" for d in range(1, depth + 1)]
        sub = root_path.joinpath(*parts)
        sub.mkdir(parents=True, exist_ok=True)
        subfolders.append(sub)

    size_tiers = [1500, 3200, 24576, 65536, 262144, 524288]

    dup_master_path = root_path / "dup_master_reference.jpg"
    _write_minimal_jpeg(dup_master_path, size_px=(24, 24), color=(180, 90, 60))
    _pad_to_size(dup_master_path, 16384, seed=seed + 999)
    dup_master_bytes = dup_master_path.read_bytes()

    created_files = 1
    duplicate_exact_count = 0
    same_name_diff_content_count = 0
    corrupted_count = 0
    chinese_and_long_name_count = 0

    for i in range(count - 1):
        folder = subfolders[i % len(subfolders)]
        is_cn_long = (i % 13 == 0)
        fname = _build_filename(i, is_chinese_long=is_cn_long)
        if is_cn_long:
            chinese_and_long_name_count += 1

        dest = folder / fname

        if i % 17 == 0 and duplicate_exact_count < max(1, count // 20):
            dest.write_bytes(dup_master_bytes)
            duplicate_exact_count += 1
        elif i % 19 == 0 and same_name_diff_content_count < max(1, count // 25):
            diff_path = subfolders[(i + 7) % len(subfolders)] / f"shared_name_{i % 30:02d}.jpg"
            _write_minimal_jpeg(
                diff_path,
                size_px=(16, 16),
                color=((i * 29) % 255, (i * 53) % 255, (i * 97) % 255),
            )
            _pad_to_size(diff_path, 3000 + (i * 137) % 12000, seed=seed + i + 5000)
            dest = diff_path
            same_name_diff_content_count += 1
        elif i % 23 == 0 and corrupted_count < max(1, count // 30):
            corrupt_type = i % 3
            if corrupt_type == 0:
                dest.write_bytes(b"\xff\xd8\xff\xe0CORRUPTED_TRUNCATED_JPEG_" + os.urandom(64))
            elif corrupt_type == 1:
                dest.write_bytes(b"NOT_AN_IMAGE_FILE_CORRUPT_PAYLOAD_" + str(i).encode("ascii") * 32)
            else:
                dest.write_bytes(b"")
            corrupted_count += 1
        else:
            c = ((i * 37 + 15) % 256, (i * 71 + 45) % 256, (i * 113 + 90) % 256)
            _write_minimal_jpeg(dest, size_px=(16, 16), color=c)
            target_sz = size_tiers[i % len(size_tiers)] + (i % 1024)
            _pad_to_size(dest, target_sz, seed=seed + i)

        if dest.exists():
            created_files += 1

    elapsed = time.perf_counter() - t0
    return StressDatasetSummary(
        target_count=count,
        created_files=created_files,
        duplicate_exact_count=duplicate_exact_count,
        same_name_diff_content_count=same_name_diff_content_count,
        corrupted_count=corrupted_count,
        chinese_and_long_name_count=chinese_and_long_name_count,
        max_depth=max_depth,
        generation_seconds=round(elapsed, 4),
    )


def default_file_processor(file_path: Path) -> Dict[str, Any]:
    h = hashlib.sha256()
    total_bytes = 0
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            total_bytes += len(chunk)
            h.update(chunk)

    is_valid_image = False
    if file_path.suffix.lower() in (".jpg", ".jpeg", ".png", ".tif", ".tiff"):
        try:
            with Image.open(file_path) as im:
                im.verify()
            is_valid_image = True
        except Exception:
            is_valid_image = False

    return {
        "path": str(file_path),
        "sha256": h.hexdigest(),
        "size": total_bytes,
        "valid_image": is_valid_image,
    }


def run_stress_benchmark(
    scale: int,
    max_depth: int = 4,
    processor: Optional[Callable[[Path], Any]] = None,
    keep_temp: bool = False,
) -> StressBenchmarkReport:
    proc_fn = processor or default_file_processor
    temp_dir = Path(tempfile.mkdtemp(prefix=f"pm_stress_{scale}_"))
    try:
        tracemalloc.start()
        _, initial_peak_rss = _get_process_memory_mb()

        summary = generate_stress_dataset(
            root_dir=temp_dir / "dataset",
            count=scale,
            max_depth=max_depth,
        )

        scan_t0 = time.perf_counter()
        discovered: List[Path] = []
        for dirpath, _, filenames in os.walk(temp_dir / "dataset"):
            for fname in filenames:
                p = Path(dirpath) / fname
                if p.is_file():
                    discovered.append(p)
        scan_seconds = time.perf_counter() - scan_t0

        proc_t0 = time.perf_counter()
        total_bytes = 0
        for p in discovered:
            try:
                total_bytes += p.stat().st_size
            except OSError:
                pass
            proc_fn(p)
        process_seconds = max(time.perf_counter() - proc_t0, 1e-9)

        _, tm_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        curr_rss, peak_rss = _get_process_memory_mb()
        effective_peak_rss = max(peak_rss, initial_peak_rss, curr_rss)

        files_per_sec = len(discovered) / process_seconds
        throughput_mb_sec = (total_bytes / (1024.0 * 1024.0)) / process_seconds

        return StressBenchmarkReport(
            scale=scale,
            temp_root=str(temp_dir),
            dataset_summary=asdict(summary),
            scan_seconds=round(scan_seconds, 4),
            process_seconds=round(process_seconds, 4),
            files_per_second=round(files_per_sec, 2),
            total_bytes_scanned=total_bytes,
            throughput_mb_per_second=round(throughput_mb_sec, 2),
            current_memory_mb=round(curr_rss, 2),
            peak_memory_mb=round(effective_peak_rss, 2),
            tracemalloc_peak_mb=round(tm_peak / (1024.0 * 1024.0), 2),
            status="PASS",
        )
    finally:
        if not keep_temp and temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)


def run_multi_scale_suite(
    scales: Iterable[int] = (1000, 10000, 50000),
    output_json: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    reports: List[Dict[str, Any]] = []
    for s in scales:
        rep = run_stress_benchmark(scale=int(s))
        reports.append(asdict(rep))

    if output_json is not None:
        out_path = Path(output_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8")

    return reports


if __name__ == "__main__":
    selected_scales = [int(x) for x in sys.argv[1:]] if len(sys.argv) > 1 else [1000, 10000]
    res = run_multi_scale_suite(scales=selected_scales)
    print(json.dumps(res, ensure_ascii=False, indent=2))
