"""Apply PRISMORA's dark chrome to its own Qt dialogs, not OS dialogs."""
import ctypes
import json
import logging
import sys
from ctypes import wintypes

DARK_MODE = 20
LEGACY_DARK_MODE = 19
CAPTION_COLOR = 35
TEXT_COLOR = 36
CAPTION = 0x292929  # COLORREF, neutral grey
TEXT = 0xD4D4D4


def _dwm_function(name):
    fn = getattr(ctypes.WinDLL('dwmapi'), name)
    fn.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    fn.restype = ctypes.c_long
    return fn


def apply_dark_caption(hwnd, build, setter):
    """Return individual HRESULTs; failure must never block a dialog."""
    results = {}
    def set_value(attribute, value):
        data = ctypes.c_uint32(value)
        results[attribute] = setter(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data))
        return results[attribute] == 0
    if not set_value(DARK_MODE, 1) and build < 22000:
        set_value(LEGACY_DARK_MODE, 1)
    if build >= 22000:
        set_value(CAPTION_COLOR, CAPTION)
        set_value(TEXT_COLOR, TEXT)
    return results


def install_dialog_chrome(app):
    if sys.platform != 'win32':
        return None
    from PySide6.QtCore import QObject, QEvent, Qt
    from PySide6.QtWidgets import QDialog, QFileDialog
    try:
        setter = _dwm_function('DwmSetWindowAttribute')
        build = sys.getwindowsversion().build
    except (OSError, AttributeError):
        logging.warning('DWM dialog chrome unavailable', exc_info=True)
        return None

    class DialogChrome(QObject):
        def eventFilter(self, obj, event):
            if event.type() != QEvent.Type.Show or not isinstance(obj, QDialog):
                return False
            try:
                if not obj.isWindow() or obj.windowFlags() & Qt.WindowType.FramelessWindowHint:
                    return False
                # Do not force creation of an HWND for a native OS file picker.
                if isinstance(obj, QFileDialog) and not obj.testOption(QFileDialog.Option.DontUseNativeDialog):
                    return False
                hwnd = int(obj.winId())
                results = apply_dark_caption(hwnd, build, setter)
                # CAPTION_COLOR and TEXT_COLOR are documented setter-only attributes.
                # Persist the real native call results on the QObject (also survives
                # a different Python wrapper for a static Qt modal dialog).
                obj.setProperty('prismoraDwmCaptionStatus', json.dumps({
                    'hwnd': hwnd, 'build': build, 'results': results}))
                if build >= 22000 and (results[CAPTION_COLOR] or results[TEXT_COLOR]):
                    logging.warning('DWM caption attributes failed: %s', results)
                elif results[DARK_MODE] and results.get(LEGACY_DARK_MODE, -1):
                    logging.debug('DWM dark frame unsupported: %s', results)
            except Exception:
                logging.warning('Dialog chrome could not be applied', exc_info=True)
            return False  # never consume modal or keyboard events

    event_filter = DialogChrome(app)
    app.installEventFilter(event_filter)
    return event_filter


def require_caption_applied(status, hwnd):
    """Validate real Show-event setter results; not a visual pixel assertion."""
    record = json.loads(status or '{}')
    assert record.get('hwnd') == hwnd, ('DWM status missing or stale HWND', record)
    assert record.get('build', 0) >= 22000, ('DWM unsupported build', record)
    results = record.get('results', {})
    for attr in (CAPTION_COLOR, TEXT_COLOR):
        assert results.get(str(attr)) == 0, ('DWM setter failed or missing', attr, results)
    return results
