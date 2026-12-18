"""Opt-in screenshot routing for the existing immutable archive planners.

Explicit source evidence only: ordinary PNGs and missing EXIF are not
screenshots. No image conversion, metadata writes or filesystem mutations.
"""
from pathlib import Path
import re
from batch_rename_rules import normalize_capture_date, UNKNOWN_CAPTURE_DATE
from takeout import media_groups, safe_relative

IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff'}
FOLDER_NAMES = {'screenshot', 'screenshots', 'screen shot', 'screen shots',
                '截圖', '截图', '螢幕截圖', '屏幕截图'}
PREFIX = re.compile(
    r'^(?:screen[ _-]?shot|螢幕截圖|屏幕截图|截圖|截图)(?=$|[ _().-]|\d)',
    re.IGNORECASE)
APP_CAPTURE = re.compile(r'^capture_(\d{4})(\d{2})(\d{2})_\d{6}_\d{6}$', re.IGNORECASE)
DATE_PREFIX = re.compile(r'^[ _.-]*(\d{4})[-_.]?(\d{2})[-_.]?(\d{2})(?!\d)')


def screenshot_reason(path):
    p = Path(path)
    if p.suffix.casefold() not in IMAGE_EXTS:
        return ''
    if APP_CAPTURE.fullmatch(p.stem):
        return 'PRISMORA 擷取檔名'
    if PREFIX.match(p.stem):
        return '截圖檔名前綴'
    if any(part.casefold() in FOLDER_NAMES for part in p.parent.parts):
        return '截圖來源資料夾'
    return ''


def screenshot_date(path, metadata_date, override=''):
    if override:
        return override
    p = Path(path)
    app = APP_CAPTURE.fullmatch(p.stem)
    if app:
        valid = normalize_capture_date('-'.join(app.groups()))
        if valid != UNKNOWN_CAPTURE_DATE:
            return valid
    match = PREFIX.match(p.stem)
    if match:
        date = DATE_PREFIX.match(p.stem[match.end():])
        if date:
            valid = normalize_capture_date('-'.join(date.groups()))
            if valid != UNKNOWN_CAPTURE_DATE:
                return valid
    return normalize_capture_date(metadata_date)


class ArchiveNamer:
    """Same frozen classification and sequence for live preview and execution."""
    def __init__(self, normal, profile, paths, overrides=None):
        self.normal = normal
        self.profile = dict(profile)
        self.reasons = {}
        self.indices = {}
        self.active = profile['screenshot_folder_enabled'] or profile['screenshot_name_mode'] != 0
        self.folder = profile['screenshot_folder']
        overrides = {Path(k).absolute(): v for k,v in (overrides or {}).items()}
        if not self.active:
            return
        for group in media_groups(dict.fromkeys(Path(p).absolute() for p in paths)):
            first = group[0]
            # Never split a Live Photo or classify one as a screenshot.
            if len(group) != 1 or first.suffix.casefold() not in IMAGE_EXTS:
                continue
            reason = screenshot_reason(first)
            if first in overrides:
                reason = '手動指定截圖' if overrides[first] else ''
            if reason:
                self.indices[first] = len(self.indices)
                self.reasons[first] = reason

    def classification(self, path):
        return self.reasons.get(Path(path).absolute(), '')

    def __call__(self, path, index, date):
        path = Path(path)
        key = path.absolute()
        if key not in self.indices:
            return self.normal(path, index, date)
        p = self.profile
        day = screenshot_date(path, date, p['date_override'])
        # Keep the existing archive hierarchy, based on the screenshot's
        # available date; do not save the inferred date into EXIF.
        base = Path(self.normal(path, index, day.replace('-', ':') if day != UNKNOWN_CAPTURE_DATE else None))
        folder = base.parent
        if p['screenshot_folder_enabled']:
            folder = Path(self.folder) / folder
        mode = p['screenshot_name_mode']
        if mode == 0:
            filename = base.name
        elif mode == 3:
            filename = path.name
        else:
            label = day[:4] if mode == 2 and day != UNKNOWN_CAPTURE_DATE else day
            number = str(p['start'] + self.indices[key]).zfill(p['digits'])
            filename = f'截圖_{label}_{number}{path.suffix}'
        return str(safe_relative(folder / filename))
