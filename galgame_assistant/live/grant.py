"""Use an explicit, per-session Windows picker grant. Never choose on user's behalf."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from .. import win32_utils as win
from . import _wgc
from .capture import _rgb
from .types import CaptureDenied, ReadUnavailable
from .windows import ChatTarget, validate_target


def _unique_caption(target: ChatTarget) -> bool:
    # GraphicsCaptureItem exposes a title, not its originating HWND. Do not
    # accept a lookalike or duplicate title, even if its dimensions also match.
    find = win.user32.FindWindowExW
    hwnd = find(None, None, None, target.title)
    return hwnd == target.hwnd and not find(None, hwnd, None, target.title)


def _window_sizes(info: win.WindowInfo) -> set[tuple[int, int]]:
    sizes = {(info.width, info.height)}
    rect = wintypes.RECT()
    # WGC may report DWM's visible frame without the invisible resize handles.
    if _wgc._dwm.DwmGetWindowAttribute(info.hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)) == 0:
        sizes.add((rect.right - rect.left, rect.bottom - rect.top))
    return sizes


def check_grant(item, target: ChatTarget, *, active: bool = False) -> None:
    info = validate_target(target)
    if info is None or item.display_name != target.title or not _unique_caption(target):
        raise CaptureDenied("未匹配到唯一的目标窗口。请勿选择屏幕、重名窗口或其他应用。")
    size = item.size
    if (size.width, size.height) not in _window_sizes(info):
        if active:
            raise ReadUnavailable("正在等窗口尺寸同步，请暂时停止调整大小")
        raise CaptureDenied("所选画面与目标窗口大小不符，请重新选择独立聊天窗口。")


class GrantedCapture:
    """The in-memory Windows grant is agile; only the reader thread owns D3D."""

    def __init__(self, item, target: ChatTarget):
        from winrt import runtime

        self._target = target
        self._owner = _wgc.window_owner(target.hwnd)
        runtime.init_apartment(runtime.ApartmentType.MULTI_THREADED)
        try:
            check_grant(item, target)
            self._source = _wgc._Wgc(item)
        except Exception:
            runtime.uninit_apartment()
            raise

    def grab(self):
        hwnd = self._target.hwnd
        try:
            _wgc._check_capture(hwnd, self._owner)
            check_grant(self._source.item, self._target, active=True)
            dims, raw = self._source.grab()
            _wgc._check_capture(hwnd, self._owner)
            check_grant(self._source.item, self._target, active=True)
            return _rgb(dims, raw)
        except ReadUnavailable as exc:
            if str(exc) in (_wgc._DENIED, _wgc._WGC_DENIED, _wgc._GONE):
                raise CaptureDenied("本次窗口授权已失效，请重新选择。") from exc
            raise
        except OSError as exc:
            raise CaptureDenied("本次窗口授权不可用，请重新选择。") from exc

    def close(self) -> None:
        from winrt import runtime

        if self._source is not None:
            try:
                self._source.close()
            finally:
                self._source = None
                runtime.uninit_apartment()
