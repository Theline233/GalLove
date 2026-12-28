from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    class_name: str
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)


IS_WINDOWS = os.name == "nt"

HOTKEY_ID_CAPTURE = 1
HOTKEY_ID_CLIPBOARD = 2
HOTKEY_ID_TOGGLE = 3

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_NOREPEAT = 0x4000
VK_C = 0x43
VK_G = 0x47
VK_H = 0x48


if IS_WINDOWS:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    SW_RESTORE = 9
    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    VK_CONTROL = 0x11
    VK_V = 0x56

    ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [
            ("mi", MOUSEINPUT),
            ("ki", KEYBDINPUT),
            ("hi", HARDWAREINPUT),
        ]

    class INPUT(ctypes.Structure):
        _fields_ = [
            ("type", wintypes.DWORD),
            ("union", _INPUT_UNION),
        ]

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.RegisterHotKey.restype = wintypes.BOOL
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL


def _read_window_info(hwnd: int) -> WindowInfo | None:
    if not IS_WINDOWS or not hwnd or not user32.IsWindow(hwnd):
        return None
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None

    title_len = user32.GetWindowTextLengthW(hwnd)
    title_buf = ctypes.create_unicode_buffer(max(title_len + 1, 1))
    user32.GetWindowTextW(hwnd, title_buf, len(title_buf))

    cls_buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, cls_buf, len(cls_buf))

    return WindowInfo(
        hwnd=int(hwnd),
        title=title_buf.value.strip(),
        class_name=cls_buf.value.strip(),
        left=int(rect.left),
        top=int(rect.top),
        right=int(rect.right),
        bottom=int(rect.bottom),
    )


def get_window_info(hwnd: int) -> WindowInfo | None:
    return _read_window_info(hwnd)


def get_foreground_window_info(exclude_pid: int) -> WindowInfo | None:
    if not IS_WINDOWS:
        return None
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if int(pid.value) == int(exclude_pid):
        return None
    info = _read_window_info(int(hwnd))
    if info is None or info.width < 120 or info.height < 80:
        return None
    return info


def find_wechat_window() -> WindowInfo | None:
    """Find PC WeChat main window without touching WeChat process memory or DB."""
    if not IS_WINDOWS:
        return None

    candidates: list[WindowInfo] = []

    @WNDENUMPROC
    def enum_cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        info = _read_window_info(int(hwnd))
        if info is None or info.width < 300 or info.height < 300:
            return True
        if info.class_name == "WeChatMainWndForPC":
            candidates.insert(0, info)
        elif info.title in ("微信", "WeChat") or "WeChatMain" in info.class_name:
            candidates.append(info)
        return True

    user32.EnumWindows(enum_cb, 0)
    return candidates[0] if candidates else None


def _make_key_input(vk: int, key_up: bool = False) -> INPUT:
    flags = KEYEVENTF_KEYUP if key_up else 0
    return INPUT(
        type=INPUT_KEYBOARD,
        union=_INPUT_UNION(
            ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
        ),
    )


def activate_and_paste(hwnd: int) -> bool:
    """Focus target window and press Ctrl+V. Strictly NEVER presses Enter."""
    if not IS_WINDOWS or not hwnd or not user32.IsWindow(hwnd):
        return False

    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
            time.sleep(0.06)

        fg_hwnd = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        cur_tid = kernel32.GetCurrentThreadId()
        attached = False

        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))

        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(cur_tid, fg_tid, False)

        time.sleep(0.08)

        # Send ONLY Ctrl+V (never Enter)
        seq = (INPUT * 4)(
            _make_key_input(VK_CONTROL, False),
            _make_key_input(VK_V, False),
            _make_key_input(VK_V, True),
            _make_key_input(VK_CONTROL, True),
        )
        sent = user32.SendInput(4, seq, ctypes.sizeof(INPUT))
        return sent == 4
    except Exception:
        return False


def register_global_hotkeys() -> list[int]:
    """Register Alt+G (capture), Alt+C (clipboard), Alt+H (toggle). Returns registered IDs."""
    if not IS_WINDOWS:
        return []
    registered: list[int] = []
    specs = (
        (HOTKEY_ID_CAPTURE, MOD_ALT | MOD_NOREPEAT, VK_G),
        (HOTKEY_ID_CLIPBOARD, MOD_ALT | MOD_NOREPEAT, VK_C),
        (HOTKEY_ID_TOGGLE, MOD_ALT | MOD_NOREPEAT, VK_H),
    )
    for hotkey_id, mods, vk in specs:
        if user32.RegisterHotKey(None, hotkey_id, mods, vk):
            registered.append(hotkey_id)
    return registered


def unregister_global_hotkeys(registered_ids: list[int]) -> None:
    if not IS_WINDOWS:
        return
    for hotkey_id in registered_ids:
        user32.UnregisterHotKey(None, hotkey_id)


def create_hotkey_event_filter(callback: Callable[[int], None]):
    """Create a QAbstractNativeEventFilter to dispatch Windows WM_HOTKEY messages."""
    from PySide6.QtCore import QAbstractNativeEventFilter

    class _WinHotkeyFilter(QAbstractNativeEventFilter):
        def nativeEventFilter(self, event_type, message):
            if IS_WINDOWS and event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    callback(int(msg.wParam))
                    return True, 0
            return False, 0

    return _WinHotkeyFilter()
