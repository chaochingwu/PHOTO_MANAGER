"""Select visible Windows desktop windows; never capture a hidden/minimized target."""
import os


def _user32():
    if os.name!='nt':raise RuntimeError('指定視窗擷取僅支援 Windows')
    import ctypes
    from ctypes import wintypes as wt
    api=ctypes.WinDLL('user32',use_last_error=True)
    for name in ('IsWindow','IsWindowVisible','IsIconic','SetForegroundWindow'):
        fn=getattr(api,name);fn.argtypes=[wt.HWND];fn.restype=wt.BOOL
    api.GetWindowTextLengthW.argtypes=[wt.HWND];api.GetWindowTextLengthW.restype=ctypes.c_int
    api.GetWindowTextW.argtypes=[wt.HWND,wt.LPWSTR,ctypes.c_int];api.GetWindowTextW.restype=ctypes.c_int
    api.GetWindowThreadProcessId.argtypes=[wt.HWND,ctypes.POINTER(wt.DWORD)];api.GetWindowThreadProcessId.restype=wt.DWORD
    api.GetForegroundWindow.argtypes=[];api.GetForegroundWindow.restype=wt.HWND
    api.IsChild.argtypes=[wt.HWND,wt.HWND];api.IsChild.restype=wt.BOOL
    api.GetClassNameW.argtypes=[wt.HWND,wt.LPWSTR,ctypes.c_int];api.GetClassNameW.restype=ctypes.c_int
    api.GetWindowRect.argtypes=[wt.HWND,ctypes.POINTER(wt.RECT)];api.GetWindowRect.restype=wt.BOOL
    api.PostMessageW.argtypes=[wt.HWND,wt.UINT,wt.WPARAM,wt.LPARAM];api.PostMessageW.restype=wt.BOOL
    api.GetAsyncKeyState.argtypes=[ctypes.c_int];api.GetAsyncKeyState.restype=ctypes.c_short
    return api


def visible_windows():
    import ctypes
    from ctypes import wintypes as wt
    api=_user32();rows=[]
    callback_type=ctypes.WINFUNCTYPE(wt.BOOL,wt.HWND,wt.LPARAM)
    @callback_type
    def collect(hwnd,_):
        if not api.IsWindowVisible(hwnd) or api.IsIconic(hwnd):return True
        pid=wt.DWORD();api.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
        if pid.value==os.getpid():return True
        length=api.GetWindowTextLengthW(hwnd)
        if length:
            buf=ctypes.create_unicode_buffer(length+1);api.GetWindowTextW(hwnd,buf,len(buf))
            if buf.value.strip():rows.append((int(hwnd),pid.value,buf.value))
        return True
    api.EnumWindows.argtypes=[callback_type,wt.LPARAM];api.EnumWindows.restype=wt.BOOL
    if not api.EnumWindows(collect,0):raise OSError('無法列出Windows視窗')
    return rows


def validate_window(target, *, foreground=False, api=None):
    import ctypes
    from ctypes import wintypes as wt
    api=api or _user32();hwnd,pid,_=target
    if not api.IsWindow(hwnd) or not api.IsWindowVisible(hwnd) or api.IsIconic(hwnd):
        raise RuntimeError('指定視窗已關閉、隱藏或最小化')
    current=wt.DWORD();api.GetWindowThreadProcessId(hwnd,ctypes.byref(current))
    if current.value!=pid:raise RuntimeError('指定視窗已變更')
    if foreground and api.GetForegroundWindow()!=hwnd:raise RuntimeError('請將指定視窗切到最前方後重試')
    return hwnd


def activate_window(target):
    api=_user32();hwnd=validate_window(target,api=api)
    api.SetForegroundWindow(hwnd)  # Windows may refuse; validate again before capture.


def visible_controls(target):
    """Native child HWNDs only; browser DOM/UIA elements are not HWNDs."""
    import ctypes
    from ctypes import wintypes as wt
    api=_user32();parent=validate_window(target,api=api);rows=[]
    callback_type=ctypes.WINFUNCTYPE(wt.BOOL,wt.HWND,wt.LPARAM)
    @callback_type
    def collect(hwnd,_):
        if len(rows)>=200:return False
        rect=wt.RECT();pid=wt.DWORD();api.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
        if pid.value!=target[1] or not api.IsWindowVisible(hwnd) or not api.GetWindowRect(hwnd,ctypes.byref(rect)):return True
        if rect.right-rect.left<24 or rect.bottom-rect.top<24:return True
        buf=ctypes.create_unicode_buffer(256);api.GetClassNameW(hwnd,buf,len(buf))
        rows.append((int(hwnd),pid.value,f'{buf.value}｜{rect.right-rect.left} × {rect.bottom-rect.top}'))
        return True
    api.EnumChildWindows.argtypes=[wt.HWND,callback_type,wt.LPARAM];api.EnumChildWindows.restype=wt.BOOL
    api.EnumChildWindows(parent,collect,0)
    return rows


def capture_handle(target,control=None,*,api=None):
    api=api or _user32();parent=validate_window(target,foreground=True,api=api)
    if control is None:return parent
    child=validate_window(control,api=api)
    if control[1]!=target[1] or not api.IsChild(parent,child):raise RuntimeError('控制項已離開指定視窗')
    return child


def scroll_down(target,control=None):
    """Send one wheel step only to the selected foreground window/control."""
    import ctypes
    from ctypes import wintypes as wt
    api=_user32();hwnd=capture_handle(target,control,api=api)
    rect=wt.RECT()
    if not api.GetWindowRect(hwnd,ctypes.byref(rect)):raise RuntimeError('無法取得捲動區域')
    x=(rect.left+rect.right)//2;y=(rect.top+rect.bottom)//2
    if not (-32768<=x<=32767 and -32768<=y<=32767):raise RuntimeError('螢幕座標超出捲動範圍')
    if not api.PostMessageW(hwnd,0x020A,(-120 & 0xffff)<<16,(x & 0xffff)|((y & 0xffff)<<16)):
        raise RuntimeError('目標拒絕捲動指令')


def escape_pressed():
    return bool(_user32().GetAsyncKeyState(0x1b)&0x8000)


def grab_window(target, screen,control=None):
    from screen_capture import pixmap_to_pil
    hwnd=capture_handle(target,control)
    if screen is None:raise RuntimeError('找不到螢幕')
    pix=screen.grabWindow(hwnd)
    if capture_handle(target,control)!=hwnd:raise RuntimeError("擷取目標已變更")
    return pixmap_to_pil(pix)
