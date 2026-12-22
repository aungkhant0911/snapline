"""Small Windows helpers: DPI, monitor mapping, capture exclusion and hotkeys."""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

IS_WINDOWS = os.name == "nt"
WM_HOTKEY = 0x0312
MOD_NOREPEAT = 0x4000
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
VK_F9 = 0x78
VK_R = 0x52
WDA_EXCLUDEFROMCAPTURE = 0x11


class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


def prepare_process() -> None:
    """Set DPI awareness and a stable AppUserModelID before Qt starts."""
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Snapline.ScreenRecorder.1.0")
    except Exception:
        pass


def monitor_rect_for_hwnd(hwnd: int) -> dict[str, int] | None:
    """Return the physical rectangle of the monitor containing a window."""
    if not IS_WINDOWS or not hwnd:
        return None
    try:
        user32 = ctypes.windll.user32
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.MonitorFromWindow.restype = wintypes.HMONITOR
        hmon = user32.MonitorFromWindow(wintypes.HWND(hwnd), 2)
        if not hmon:
            return None
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            return None
        r = info.rcMonitor
        return {"left": int(r.left), "top": int(r.top), "width": int(r.right - r.left), "height": int(r.bottom - r.top)}
    except Exception:
        return None


def exclude_from_capture(hwnd: int) -> bool:
    """Keep our own overlay windows out of the capture (prevents HUD in video)."""
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
        return bool(user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), WDA_EXCLUDEFROMCAPTURE))
    except Exception:
        return False


def open_folder(path: str | Path) -> None:
    """Open a folder in Explorer, creating it if needed."""
    try:
        p = Path(path)
        folder = p if p.is_dir() else p.parent
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(str(folder))
    except Exception:
        pass


class _HotkeyEventFilter(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self._callback = callback

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        try:
            et = bytes(event_type)
        except Exception:
            et = event_type
        if et in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                msg = MSG.from_address(int(message))
                if msg.message == WM_HOTKEY and self._callback is not None:
                    self._callback(int(msg.wParam))
                    return True, 0
            except Exception:
                pass
        return False, 0


class GlobalHotkeys(QObject):
    """Ctrl+Shift+R starts a recording; F9 stops it, from any app."""

    triggered = Signal(str)

    SPECS = {
        "new": (0x1001, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_R),
        "stop": (0x1002, MOD_NOREPEAT, VK_F9),
    }

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self._hwnd: int | None = None
        self._filter = _HotkeyEventFilter(self._dispatch)
        app.installNativeEventFilter(self._filter)

    def register(self, hwnd: int) -> dict[str, bool]:
        self._hwnd = int(hwnd)
        results: dict[str, bool] = {}
        for name, (hotkey_id, mods, vk) in self.SPECS.items():
            ok = False
            if IS_WINDOWS:
                try:
                    ok = bool(ctypes.windll.user32.RegisterHotKey(wintypes.HWND(self._hwnd), hotkey_id, mods, vk))
                except Exception:
                    ok = False
            results[name] = ok
        return results

    def unregister(self) -> None:
        if IS_WINDOWS and self._hwnd:
            for hotkey_id, _, _ in self.SPECS.values():
                try:
                    ctypes.windll.user32.UnregisterHotKey(wintypes.HWND(self._hwnd), hotkey_id)
                except Exception:
                    pass
        self._hwnd = None

    def _dispatch(self, hotkey_id: int) -> None:
        for name, (known_id, _, _) in self.SPECS.items():
            if hotkey_id == known_id:
                self.triggered.emit(name)
                return