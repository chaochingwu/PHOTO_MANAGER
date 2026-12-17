"""Screen-local window placement, in Qt logical pixels (no Qt dependency)."""
from __future__ import annotations


def nearest_screen(point, areas):
    """Use a real work area, even when Qt's mixed-DPI desktop has gaps."""
    if not areas:
        raise ValueError('No screen work area')
    px, py = point
    def distance(area):
        x, y, w, h = area
        dx = max(x-px, 0, px-(x+w-1))
        dy = max(y-py, 0, py-(y+h-1))
        return dx*dx + dy*dy
    return min(range(len(areas)), key=lambda i: distance(areas[i]))


def fit_window(area, size, minimum=(1, 1), origin=None):
    """Fit to available screen; if minimum exceeds screen, keep top-left reachable.

    No blanket DPI override and no assumption that the screen begins at (0, 0).
    """
    x, y, aw, ah = area
    if aw <= 0 or ah <= 0:
        raise ValueError('Invalid screen work area')
    w = max(minimum[0], min(max(1, size[0]), aw))
    h = max(minimum[1], min(max(1, size[1]), ah))
    ox, oy = origin if origin is not None else (x+(aw-w)//2, y+(ah-h)//2)
    return (max(x, min(ox, x+max(0, aw-w))),
            max(y, min(oy, y+max(0, ah-h))), w, h)


def drag_window(area, pointer, size, anchor, minimum=(1, 1)):
    """Restore/move using the horizontal fraction of the grabbed title bar."""
    _, _, w, h = fit_window(area, size, minimum)
    fx, offset_y = anchor
    return fit_window(area, (w,h), minimum,
                      (pointer[0]-round(w*max(0.,min(1.,fx))), pointer[1]-offset_y))
