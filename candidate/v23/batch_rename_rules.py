"""Pure in-place rename name templates. No filesystem mutation or implicit metadata reads."""
import datetime
import re
from pathlib import Path

TOKEN = re.compile(r'%D|%N|\*')
UNKNOWN_CAPTURE_DATE = 'Unknown_Date'


def normalize_capture_date(value):
    """Missing or invalid capture metadata is unknown, never an invented date."""
    if not isinstance(value, str):
        return UNKNOWN_CAPTURE_DATE
    try:
        return datetime.date.fromisoformat(value[:10].replace(':', '-')).isoformat()
    except ValueError:
        return UNKNOWN_CAPTURE_DATE


def render_stem(path, template, number, digits, date=None, *, preview_capture=False, capture_source=False):
    if not template.strip() or not 1 <= digits <= 9 or number < 0:
        raise ValueError('無效命名規則、起始值或流水號位數')
    if '%D' in template:
        if preview_capture:
            date = '[待讀拍攝日期]'
        elif capture_source:
            date = normalize_capture_date(date)
        else:
            if not date:
                raise ValueError('缺少日期：' + Path(path).name)
            date = datetime.date.fromisoformat(date).isoformat()
    values = {'*': Path(path).stem, '%N': str(number).zfill(digits), '%D': date or ''}
    return TOKEN.sub(lambda m: values[m.group()], template)


def stems_for(paths, template, start, digits, date=None, *, date_reader=None):
    capture_source = date_reader is not None and '%D' in template
    return [render_stem(p, template, start+i, digits,
                        date_reader(p) if capture_source else date, capture_source=capture_source)
            for i, p in enumerate(paths)]


def unchanged_gallery_order(paths, stats, ext_filter, mode, row_keys, remap):
    """Return True only when the existing displayed row order remains correct."""
    ordered = sorted(paths, key=(lambda p: stats.get(str(p), (0,0))[1]) if mode=='modified' else lambda p:p.name.casefold(), reverse=mode in ('modified','name_desc'))
    expected = (str(p) for p in ordered if ext_filter is None or p.suffix.lower() in ext_filter)
    from itertools import zip_longest
    return all(a == b for a,b in zip_longest((remap.get(k,k) for k in row_keys),expected))
