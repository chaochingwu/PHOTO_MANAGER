"""Log Windows resource counters alongside each isolated stress gate."""
import atexit
import ctypes
import time
from ctypes import wintypes


class Counters(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("page_faults", wintypes.DWORD),
        *((name, ctypes.c_size_t) for name in (
            "peak_ws", "ws", "peak_paged", "paged", "peak_nonpaged",
            "nonpaged", "page_file", "peak_page_file", "private",
        )),
    ]


def track():
    start = time.perf_counter()

    @atexit.register
    def report():
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        ok = ctypes.windll.psapi.GetProcessMemoryInfo(
            ctypes.c_void_p(-1), ctypes.byref(counters), counters.cb
        )
        print("Elapsed seconds", time.perf_counter() - start, "CPU seconds", time.process_time())
        if ok:
            print("Working Set", counters.ws, "Peak Working Set", counters.peak_ws,
                  "Private Bytes", counters.private, flush=True)
        else:
            print("Windows memory NOT_MEASURED", flush=True)
