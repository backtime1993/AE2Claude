"""Optional per-user startup positioning of the current Windows AE editor."""
import ctypes
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import threading
import time


class MonitorInfo(ctypes.Structure):
    _fields_ = [("size", W.DWORD), ("monitor", W.RECT), ("work", W.RECT), ("flags", W.DWORD)]


def _position(role, stop):
    u = ctypes.WinDLL("user32", use_last_error=True)
    enum_window = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    enum_monitor = ctypes.WINFUNCTYPE(W.BOOL, W.HANDLE, W.HDC, ctypes.POINTER(W.RECT), W.LPARAM)
    def api(name, result, *params):
        f = getattr(u, name)
        f.restype, f.argtypes = result, params
        return f
    dpi = api("SetThreadDpiAwarenessContext", W.HANDLE, W.HANDLE)
    windows = api("EnumWindows", W.BOOL, enum_window, W.LPARAM)
    monitors = api("EnumDisplayMonitors", W.BOOL, W.HDC, ctypes.POINTER(W.RECT), enum_monitor, W.LPARAM)
    get_pid = api("GetWindowThreadProcessId", W.DWORD, W.HWND, ctypes.POINTER(W.DWORD))
    class_name = api("GetClassNameW", ctypes.c_int, W.HWND, W.LPWSTR, ctypes.c_int)
    visible = api("IsWindowVisible", W.BOOL, W.HWND)
    enabled = api("IsWindowEnabled", W.BOOL, W.HWND)
    minimized = api("IsIconic", W.BOOL, W.HWND)
    zoomed = api("IsZoomed", W.BOOL, W.HWND)
    rect = api("GetWindowRect", W.BOOL, W.HWND, ctypes.POINTER(W.RECT))
    info = api("GetMonitorInfoW", W.BOOL, W.HANDLE, ctypes.POINTER(MonitorInfo))
    move = api("SetWindowPos", W.BOOL, W.HWND, W.HWND, ctypes.c_int, ctypes.c_int,
               ctypes.c_int, ctypes.c_int, W.UINT)
    editors = []
    @enum_window
    def editor(hwnd, unused):
        owner = W.DWORD()
        get_pid(hwnd, ctypes.byref(owner))
        if owner.value == os.getpid() and visible(hwnd) and enabled(hwnd) and not minimized(hwnd):
            name = ctypes.create_unicode_buffer(128)
            class_name(hwnd, name, len(name))
            if name.value.startswith("AE_CApplication"):
                editors.append(hwnd)
        return True
    screens = []
    @enum_monitor
    def screen(handle, dc, bounds, data):
        entry = MonitorInfo()
        entry.size = ctypes.sizeof(entry)
        if info(handle, ctypes.byref(entry)):
            screens.append(entry)
        return True
    old = dpi(W.HANDLE(-4))
    if not old:
        return
    try:
        last = None
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline and not stop.wait(.5):
            editors.clear()
            windows(editor, 0)
            if len(editors) != 1:
                last = None
                continue
            h = editors[0]
            box = W.RECT()
            if not rect(h, ctypes.byref(box)):
                continue
            current = (h,box.left,box.top,box.right,box.bottom)
            if current != last:
                last = current
                continue
            screens.clear()
            monitors(None, None, screen, 0)
            primary = next((m for m in screens if m.flags & 1), None)
            if primary is None:
                return
            left = [m for m in screens if m.monitor.right <= primary.monitor.left]
            target = max(left, key=lambda m:m.monitor.right) if left and role == "left" else primary
            area = target.work
            width, height = box.right-box.left, box.bottom-box.top
            if not zoomed(h):
                width=min(width,area.right-area.left)
                height=min(height,area.bottom-area.top)
            x=(area.left+area.right-width)//2
            y=(area.top+area.bottom-height)//2
            if abs(box.left-x)<=1 and abs(box.top-y)<=1 and box.right-box.left==width and box.bottom-box.top==height:
                return
            if not move(h,None,x,y,width,height,0x0214):
                return
            # One correction after a cross-monitor DPI or maximized-window resize.
            if stop.wait(.35) or not rect(h,ctypes.byref(box)):
                return
            x=(area.left+area.right-(box.right-box.left))//2
            y=(area.top+area.bottom-(box.bottom-box.top))//2
            if abs(box.left-x)>1 or abs(box.top-y)>1:
                move(h,None,x,y,0,0,0x0215)
            return
    finally:
        dpi(old)


def start(script_path):
    if os.name != "nt":
        return None
    host = next((part for part in Path(script_path).parts if part.startswith("Adobe After Effects ")), None)
    if not host:
        return None
    try:
        config = Path(os.environ["LOCALAPPDATA"]) / "AE2Claude" / "window-placement.json"
        role = json.loads(config.read_text("utf-8-sig"))[host]
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if role not in ("primary","left"):
        return None
    stop = threading.Event()
    worker = threading.Thread(target=_position, args=(role,stop), name="AE-window-startup",daemon=True)
    worker.start()
    return stop,worker


def finish(task):
    if task:
        stop,worker = task
        stop.set()
        worker.join()
