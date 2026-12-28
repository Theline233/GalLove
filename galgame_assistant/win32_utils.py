from __future__ import annotations

import ctypes
import ntpath
import os
import re
import time
import unicodedata
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class WindowInfo:
    hwnd: int
    title: str = field(repr=False)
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


_QT_WINDOW = re.compile(r"Qt[56][0-9]*QWindowIcon")
_UNREAD = r"[\[(]\s*\d+\+?\s*(?:(?:条|條)?(?:新|未读|未讀)?(?:消息|訊息)|(?:new |unread )?messages?)?\s*[\])]"
_APP_TITLES = {"微信", "wechat", "weixin", "微信电脑版", "微信電腦版", "wechat for windows", "weixin for windows"}

if IS_WINDOWS:
    # Private DLL wrappers: do not change ctypes signatures used by other readers.
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    GA_ROOT = 2
    GW_OWNER = 4
    GWL_STYLE = -16
    GWL_EXSTYLE = -20
    WS_MAXIMIZEBOX = 0x10000
    WS_MINIMIZEBOX = 0x20000
    WS_THICKFRAME = 0x40000
    WS_EX_DLGMODALFRAME = 0x1
    WS_EX_TOPMOST = 0x8
    WS_EX_TOOLWINDOW = 0x80
    WS_EX_APPWINDOW = 0x40000
    WS_EX_NOACTIVATE = 0x08000000
    HWND_BOTTOM = 1
    SWP_NOSIZE = 0x1
    SWP_NOMOVE = 0x2
    SWP_NOACTIVATE = 0x10
    SWP_NOOWNERZORDER = 0x200
    SWP_ASYNCWINDOWPOS = 0x4000
    SW_SHOWMINIMIZED = 2
    SW_SHOWNOACTIVATE = 4
    WPF_RESTORETOMAXIMIZED = 0x2
    MONITOR_DEFAULTTONULL = 0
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

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("hwndActive", wintypes.HWND),
            ("hwndFocus", wintypes.HWND),
            ("hwndCapture", wintypes.HWND),
            ("hwndMenuOwner", wintypes.HWND),
            ("hwndMoveSize", wintypes.HWND),
            ("hwndCaret", wintypes.HWND),
            ("rcCaret", wintypes.RECT),
        ]

    class WINDOWPLACEMENT(ctypes.Structure):
        _fields_ = [
            ("length", wintypes.UINT),
            ("flags", wintypes.UINT),
            ("showCmd", wintypes.UINT),
            ("ptMinPosition", wintypes.POINT),
            ("ptMaxPosition", wintypes.POINT),
            ("rcNormalPosition", wintypes.RECT),
        ]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.IsZoomed.argtypes = [wintypes.HWND]
    user32.IsZoomed.restype = wintypes.BOOL
    user32.IsWindowEnabled.argtypes = [wintypes.HWND]
    user32.IsWindowEnabled.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = wintypes.LONG
    user32.FindWindowExW.argtypes = [
        wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
    ]
    user32.FindWindowExW.restype = wintypes.HWND
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
    user32.GetWindowPlacement.restype = wintypes.BOOL
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindowAsync.restype = wintypes.BOOL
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
    user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
    user32.GetGUIThreadInfo.restype = wintypes.BOOL
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = wintypes.SHORT
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.RegisterHotKey.restype = wintypes.BOOL
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL


def _window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    return buf.value if user32.GetClassNameW(hwnd, buf, len(buf)) else ""


def _read_window_info(hwnd: int) -> WindowInfo | None:
    if not IS_WINDOWS or not hwnd or not user32.IsWindow(hwnd):
        return None
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None

    title_len = user32.GetWindowTextLengthW(hwnd)
    # One spare WCHAR lets us reject a caption that grew while being read,
    # instead of binding a truncated name. Keep whitespace for exact identity.
    title_buf = ctypes.create_unicode_buffer(title_len + 2)
    if user32.GetWindowTextW(hwnd, title_buf, len(title_buf)) > title_len:
        return None

    return WindowInfo(
        hwnd=int(hwnd),
        title=title_buf.value,
        class_name=_window_class(hwnd),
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


def top_level_hwnds() -> list[int]:
    """Collect handles only. Check process/class before reading any captions."""
    if not IS_WINDOWS:
        return []
    handles: list[int] = []

    @WNDENUMPROC
    def collect(hwnd: int, _lparam: int) -> bool:
        handles.append(int(hwnd))
        return True

    return handles if user32.EnumWindows(collect, 0) else []


def _window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    return pid.value if user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) else 0


def _process_identity(pid: int) -> tuple[str, int] | None:
    """Executable basename and raw creation FILETIME, from one query-only handle."""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        path = ctypes.create_unicode_buffer(32768)
        length = wintypes.DWORD(len(path))
        if not kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(length)):
            return None
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if not kernel32.GetProcessTimes(
            handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user)
        ):
            return None
        started = (created.dwHighDateTime << 32) | created.dwLowDateTime
        return (ntpath.basename(path.value).casefold(), started) if started else None
    finally:
        kernel32.CloseHandle(handle)


def _extended_style(hwnd: int) -> int | None:
    ctypes.set_last_error(0)
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    return None if style == 0 and ctypes.get_last_error() else style


def caption_key(title: str) -> str:
    """For filtering only; never use a normalized title as the binding key."""
    text = unicodedata.normalize("NFKC", title).strip().casefold()
    return re.sub(rf"^{_UNREAD}\s*|\s*{_UNREAD}$", "", text).strip()


def is_wechat_app_title(title: str) -> bool:
    return caption_key(title) in _APP_TITLES


def has_chat_frame(info: WindowInfo, pid: int) -> bool:
    """Reject fixed Qt popups at selection time, not during background polling."""
    if not _QT_WINDOW.fullmatch(info.class_name):
        return True
    style = user32.GetWindowLongW(info.hwnd, GWL_STYLE)
    if style & WS_MINIMIZEBOX and style & (WS_MAXIMIZEBOX | WS_THICKFRAME):
        return True
    # Borderless MMUI may draw its own buttons. Match class only, never child text.
    for cls in ("MMUIRenderSubWindowHW", "MMUIRenderSubWindowSW", "MMUIRenderSubWindow"):
        child = user32.FindWindowExW(info.hwnd, None, cls, None)
        if child and _window_pid(child) == pid:
            return True
    return False


def inspect_wechat_window(hwnd: int, *, main: bool) -> tuple[WindowInfo, int, int] | None:
    """Check the OS identity of a main/chat window, even when minimized or hidden."""
    if not IS_WINDOWS or not hwnd or not user32.IsWindow(hwnd):
        return None
    cls = _window_class(hwnd)
    if cls == ("WeChatMainWndForPC" if main else "ChatWnd"):
        exe = "wechat.exe"
    elif _QT_WINDOW.fullmatch(cls) or cls == ("mmui::MainWindow" if main else "mmui::ChatSingleWindow"):
        exe = "weixin.exe"
    else:
        return None
    if user32.GetAncestor(hwnd, GA_ROOT) != hwnd:
        return None
    style = _extended_style(hwnd)
    if style is None or style & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_DLGMODALFRAME):
        return None
    if user32.GetWindow(hwnd, GW_OWNER) and not style & WS_EX_APPWINDOW:
        return None
    pid = _window_pid(hwnd)
    identity = _process_identity(pid) if pid else None
    if not identity or identity[0] != exe:
        return None
    info = get_window_info(hwnd)
    if not info or info.hwnd != hwnd or info.class_name != cls or _window_pid(hwnd) != pid:
        return None
    if main and _QT_WINDOW.fullmatch(cls) and not is_wechat_app_title(info.title):
        return None
    return info, pid, identity[1]


def is_background_only(hwnd: int) -> bool:
    """Occlusion alone is fine; an invisible/iconic window must not be activated."""
    return (
        not IS_WINDOWS or not hwnd or not user32.IsWindowVisible(hwnd)
        or bool(user32.IsIconic(hwnd))
    )


def find_wechat_window() -> WindowInfo | None:
    """Find a visible PC WeChat main window, never another app with the same caption."""
    for hwnd in top_level_hwnds():
        if is_background_only(hwnd):
            continue
        snapshot = inspect_wechat_window(hwnd, main=True)
        if snapshot and snapshot[0].width >= 300 and snapshot[0].height >= 300:
            return snapshot[0]
    return None


def _make_key_input(vk: int, key_up: bool = False) -> INPUT:
    flags = KEYEVENTF_KEYUP if key_up else 0
    return INPUT(
        type=INPUT_KEYBOARD,
        union=_INPUT_UNION(
            ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
        ),
    )


def _can_lower(hwnd: int) -> bool:
    # HWND_BOTTOM would unpin a topmost window.
    if not IS_WINDOWS or not hwnd or not user32.IsWindowVisible(hwnd):
        return False
    if not user32.IsWindowEnabled(hwnd) or user32.IsZoomed(hwnd):
        return False
    style = _extended_style(hwnd)
    return style is not None and not style & WS_EX_TOPMOST


def restore_minimized_no_activate(hwnd: int) -> bool:
    """Request the OS's saved normal placement, without activating the window."""
    if not _can_lower(hwnd) or not user32.IsIconic(hwnd):
        return False
    placement = WINDOWPLACEMENT(length=ctypes.sizeof(WINDOWPLACEMENT))
    if not user32.GetWindowPlacement(hwnd, ctypes.byref(placement)):
        return False
    if placement.showCmd != SW_SHOWMINIMIZED or placement.flags & WPF_RESTORETOMAXIMIZED:
        return False
    # MonitorFromWindow uses the pre-minimize rectangle. Compare dimensions,
    # not origins: rcNormalPosition may be in workspace coordinates.
    monitor = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONULL)
    bounds = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    if not monitor or not user32.GetMonitorInfoW(monitor, ctypes.byref(bounds)):
        return False
    normal, screen = placement.rcNormalPosition, bounds.rcMonitor
    width, height = normal.right - normal.left, normal.bottom - normal.top
    if width <= 0 or height <= 0:
        return False
    if width >= screen.right - screen.left and height >= screen.bottom - screen.top:
        return False
    if not user32.IsWindowVisible(hwnd) or not user32.IsIconic(hwnd):
        return False
    return bool(user32.ShowWindowAsync(hwnd, SW_SHOWNOACTIVATE))


def lower_normal_window(hwnd: int, *, asynchronous: bool = False) -> bool:
    """Change only the z-order, never the window's size, visibility or focus."""
    if not _can_lower(hwnd) or user32.IsIconic(hwnd):
        return False
    flags = SWP_NOACTIVATE | SWP_NOOWNERZORDER | SWP_NOMOVE | SWP_NOSIZE
    if asynchronous:
        flags |= SWP_ASYNCWINDOWPOS
    return bool(user32.SetWindowPos(hwnd, HWND_BOTTOM, 0, 0, 0, 0, flags))


def _owns_keyboard_focus(hwnd: int, pid: int) -> bool:
    # Thread 0 is the foreground input queue, not the assistant's UI thread.
    gui = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    if not user32.GetGUIThreadInfo(0, ctypes.byref(gui)):
        return False
    focus = gui.hwndFocus
    return bool(
        gui.hwndActive == hwnd and focus
        and not (gui.flags & ~1)  # only GUI_CARETBLINKING, no menu/move loops
        and not gui.hwndMenuOwner and not gui.hwndMoveSize
        and user32.GetAncestor(focus, GA_ROOT) == hwnd
        and _window_pid(focus) == pid
        and user32.IsWindowEnabled(focus)
        and user32.GetForegroundWindow() == hwnd
    )


def paste_if_verified(
    hwnd: int,
    pid: int,
    still_valid: Callable[[], bool],
    still_current: Callable[[], bool] | None = None,
) -> bool:
    """Check the UI's permission before activation and again before Ctrl+V."""
    def permitted() -> bool:
        if still_current is None:
            return True
        try:
            return bool(still_current())
        except Exception:
            # A disposed page or unavailable clipboard cannot authorize input.
            return False

    if is_background_only(hwnd) or not user32.IsWindowEnabled(hwnd) or not still_valid():
        return False
    foreground = user32.GetForegroundWindow()
    if foreground != hwnd:
        if not foreground or _window_pid(foreground) != os.getpid():
            return False
        if not permitted() or not user32.SetForegroundWindow(hwnd):
            return False
        time.sleep(0.05)

    seq = (INPUT * 4)(
        _make_key_input(VK_CONTROL), _make_key_input(VK_V),
        _make_key_input(VK_V, True), _make_key_input(VK_CONTROL, True),
    )
    if not still_valid() or is_background_only(hwnd) or not user32.IsWindowEnabled(hwnd):
        return False
    # Never reuse the permission from before the activation delay. The callback
    # may itself dispatch UI events, so measure keyboard focus *after* it returns.
    if still_current is not None and (user32.GetForegroundWindow() != hwnd or not permitted()):
        return False
    # Don't turn an existing modifier chord into another shortcut.
    if any(user32.GetAsyncKeyState(key) & 0x8000 for key in (0x10, VK_CONTROL, 0x12, 0x5B, 0x5C, VK_V)):
        return False
    if not _owns_keyboard_focus(hwnd, pid):
        return False
    return user32.SendInput(len(seq), seq, ctypes.sizeof(INPUT)) == len(seq)


def activate_and_paste(hwnd: int, still_current: Callable[[], bool] | None = None) -> bool:
    """Legacy manual mode: only the verified WeChat main window is eligible."""
    snapshot = inspect_wechat_window(hwnd, main=True)
    if not snapshot:
        return False
    info, pid, started = snapshot

    def still_main() -> bool:
        current = inspect_wechat_window(hwnd, main=True)
        if not current:
            return False
        actual, actual_pid, actual_started = current
        return (
            (actual_pid, actual_started) == (pid, started)
            and (actual.title, actual.class_name) == (info.title, info.class_name)
        )

    return paste_if_verified(hwnd, pid, still_main, still_current)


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
