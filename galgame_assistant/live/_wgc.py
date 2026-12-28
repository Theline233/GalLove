"""Windows backends for live.capture. No window discovery or desktop DCs."""

from __future__ import annotations

import ctypes as ct
import sys
from contextlib import ExitStack, suppress
from ctypes import wintypes as wt
from datetime import timedelta
from threading import Condition
from time import monotonic

from .types import ReadUnavailable


_DENIED = "系统未允许捕获此窗口，请检查窗口捕获权限"
_WGC_DENIED = "Windows 拒绝捕获此窗口，请检查录屏权限（0x80070005）"
_GONE = "聊天窗口已关闭或已更换，请重新绑定"
_RESIZING = "聊天窗口大小正在变化，请稍候"
_TIMEOUT = "未能及时取得新的窗口画面"
_MAX_PIXELS = 16 * 1024 * 1024
_UPDATE_INTERVAL = timedelta(milliseconds=180)
_IDLE_REFRESH = 15.0
_RESUME_GAP = 3.0
_FRAME_TIMEOUT = 0.9


if sys.platform == "win32":
    _user = ct.WinDLL("user32", use_last_error=True)
    _dwm = ct.WinDLL("dwmapi")
    _user.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
    _user.GetWindowThreadProcessId.restype = wt.DWORD
    _user.GetAncestor.argtypes = [wt.HWND, wt.UINT]
    _user.GetAncestor.restype = wt.HWND
    _user.GetDesktopWindow.restype = wt.HWND
    _user.GetShellWindow.restype = wt.HWND
    _user.IsIconic.argtypes = [wt.HWND]
    _user.IsWindowVisible.argtypes = [wt.HWND]
    _user.GetWindowDisplayAffinity.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
    _user.GetWindowRect.argtypes = [wt.HWND, ct.POINTER(wt.RECT)]
    _user.SetThreadDpiAwarenessContext.argtypes = [wt.HANDLE]
    _user.SetThreadDpiAwarenessContext.restype = wt.HANDLE
    _dwm.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ct.c_void_p, wt.DWORD]


def window_owner(hwnd: int) -> tuple[int, int]:
    if type(hwnd) is not int or hwnd <= 0 or wt.HWND(hwnd).value != hwnd:
        raise ReadUnavailable(_GONE)
    if hwnd in (_user.GetDesktopWindow(), _user.GetShellWindow()):
        raise ReadUnavailable("请选择独立聊天窗口")
    pid = wt.DWORD()
    tid = _user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
    if not tid or not pid.value or _user.GetAncestor(hwnd, 2) != hwnd:  # GA_ROOT
        raise ReadUnavailable(_GONE)
    return pid.value, tid


def check_window(hwnd: int, owner: tuple[int, int]) -> None:
    if window_owner(hwnd) != owner:
        raise ReadUnavailable(_GONE)
    if _user.IsIconic(hwnd):
        raise ReadUnavailable("窗口已最小化，请还原后置于其他窗口后面")
    if not _user.IsWindowVisible(hwnd):
        raise ReadUnavailable("聊天窗口已隐藏，请先还原窗口")


def _check_capture(hwnd: int, owner: tuple[int, int]) -> None:
    check_window(hwnd, owner)
    cloaked = wt.DWORD()
    # DWMWA_CLOAKED: e.g. a different virtual desktop, not ordinary occlusion.
    if _dwm.DwmGetWindowAttribute(hwnd, 14, ct.byref(cloaked), ct.sizeof(cloaked)) != 0:
        raise ReadUnavailable("无法确认窗口的显示状态")
    if cloaked.value:
        raise ReadUnavailable("聊天窗口当前不可见，请移到当前桌面")
    affinity = wt.DWORD()
    if not _user.GetWindowDisplayAffinity(hwnd, ct.byref(affinity)) or affinity.value:
        raise ReadUnavailable(_DENIED)


def _size(width: int, height: int) -> tuple[int, int]:
    if min(width, height) <= 0 or max(width, height) > 16384 or width * height > _MAX_PIXELS:
        raise ReadUnavailable("窗口尺寸不适合采集，请调整聊天窗口大小")
    return width, height


class _LatestFrame:
    """Drain WGC on arrival: a full pool retains the *oldest* queued frames."""

    def __init__(self):
        self._ready = Condition()
        self._frame = None
        self._error = None
        self.closed = False

    def arrive(self, pool, _args):
        # Called on WGC's own thread. Never copy pixels or wait for the reader.
        try:
            frame = pool.try_get_next_frame()
            if frame is None:
                return
            with self._ready:
                if not self.closed:
                    frame, self._frame = self._frame, frame
                    self._ready.notify()
            if frame is not None:
                frame.close()
        except OSError as exc:
            with self._ready:
                self._error = exc.with_traceback(None)
                self._ready.notify()

    def check(self):
        if self.closed:
            raise ReadUnavailable(_GONE)
        if self._error is not None:
            raise self._error

    def take(self, deadline: float):
        with self._ready:
            while self._frame is None:
                self.check()
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return None
                self._ready.wait(remaining)
            self.check()
            frame, self._frame = self._frame, None
            return frame

    def close(self, *_args):
        with self._ready:
            self.closed = True
            frame, self._frame = self._frame, None
            self._ready.notify()
        if frame is not None:
            with suppress(OSError):
                frame.close()


class _Wgc:
    """One session per binding. None pixels mean no change, never a cached image."""

    def __init__(self, item):
        from winrt.windows.graphics.directx import DirectXPixelFormat
        from winrt.windows.graphics.directx.direct3d11.interop import create_direct3d11_device

        self.item = item
        self.device = create_direct3d11_device()
        self._format = DirectXPixelFormat.B8_G8_R8_A8_UINT_NORMALIZED
        self._running = self._pool = self._frames = None
        self._last_stamp = None
        self._last_poll = self._last_copy = 0.0

    def _start(self, dims):
        from winrt.windows.graphics.capture import Direct3D11CaptureFramePool

        frames = _LatestFrame()
        with ExitStack() as stack:
            pool = stack.enter_context(
                Direct3D11CaptureFramePool.create_free_threaded(self.device, self._format, 2, dims)
            )
            session = stack.enter_context(pool.create_capture_session(self.item))
            build = sys.getwindowsversion().build
            if build >= 19041:
                session.is_cursor_capture_enabled = False
            if build >= 26100:
                session.include_secondary_windows = False
                session.min_update_interval = _UPDATE_INTERVAL
            stack.callback(self.item.remove_closed, self.item.add_closed(frames.close))
            stack.callback(pool.remove_frame_arrived, pool.add_frame_arrived(frames.arrive))
            stack.callback(frames.close)
            session.start_capture()
            self._frames, self._pool, self._dims = frames, pool, dims
            self._running = stack.pop_all()

    def _stop(self):
        running, self._running = self._running, None
        self._pool = self._frames = None
        if running is not None:
            with suppress(OSError):
                running.close()

    def _recreate(self, dims):
        # Do not resize the actual window. Release any queued texture before
        # replacing the pool's buffers, leaving the original session active.
        frame = self._frames.take(0)
        if frame is not None:
            frame.close()
        self._pool.recreate(self.device, self._format, 2, dims)
        self._dims = dims

    def _take(self, deadline):
        # A callback already in flight can still deliver a pre-resize surface.
        while (frame := self._frames.take(deadline)) is not None:
            try:
                surface = frame.surface.description
                stamp = frame.system_relative_time
                if (surface.width, surface.height) == self._dims and (
                    self._last_stamp is None or stamp > self._last_stamp
                ):
                    self._last_stamp = stamp
                    return frame
            except Exception:
                frame.close()
                raise
            frame.close()
            if monotonic() >= deadline:
                break
        return None

    def _refresh(self, dims, deadline):
        # An unchanged Visual need not emit frames, even after a same-size
        # Recreate. Request a distinct texture, discard it and require a new
        # native-size frame. Restart only if the compositor fails this probe.
        w, h = dims
        self._recreate((w - 1 if w > 1 else 2, h))
        probe = self._take(min(deadline, monotonic() + 0.4))
        if probe is None:
            self._stop()
            self._start(dims)
        else:
            probe.close()
            self._recreate(dims)

    def _copy(self, frame, dims, deadline):
        from winrt.windows.foundation import AsyncStatus
        from winrt.windows.graphics.imaging import SoftwareBitmap

        content = frame.content_size
        if (content.width, content.height) != dims:
            raise ReadUnavailable(_RESIZING)
        op = SoftwareBitmap.create_copy_from_surface_async(frame.surface)
        if op.wait(max(0, deadline - monotonic())) == AsyncStatus.STARTED:
            op.cancel()
            raise ReadUnavailable(_TIMEOUT)
        with op.get_results() as bitmap:
            if (bitmap.pixel_width, bitmap.pixel_height) != dims:
                raise ReadUnavailable(_RESIZING)
            raw = bytearray(dims[0] * dims[1] * 4)
            bitmap.copy_to_buffer(raw)
            return raw

    def grab(self):
        if self.device is None:
            raise ReadUnavailable("窗口采集已停止")
        now = monotonic()
        deadline = now + _FRAME_TIMEOUT
        required = True
        try:
            if self._frames is not None:
                self._frames.check()
            size = self.item.size
            dims = _size(size.width, size.height)
            if self._running is None:
                self._start(dims)
            elif dims != self._dims:
                self._recreate(dims)
            elif now - self._last_poll >= _RESUME_GAP or now - self._last_copy >= _IDLE_REFRESH:
                self._refresh(dims, deadline)
            else:
                required = False

            frame = self._take(deadline if required else 0)
            if frame is None:
                if required:
                    raise ReadUnavailable(_TIMEOUT)
                raw = None
            else:
                with frame:
                    raw = self._copy(frame, dims, deadline)
                self._last_copy = monotonic()
            self._frames.check()
            size = self.item.size
            if (size.width, size.height) != dims:
                raise ReadUnavailable(_RESIZING)
            self._last_poll = monotonic()
            return dims, raw
        except Exception:
            if self._frames is not None and self._frames.closed:
                self.close()  # A closed item can never authorize a replacement.
            else:
                self._stop()
            raise

    def close(self):
        self._stop()
        if self.device is not None:
            device, self.device = self.device, None
            device.close()


class _PrintWindow:
    """Compatibility path only for builds or installations without WGC."""

    def __init__(self, hwnd: int):
        self.hwnd = hwnd
        gdi = self.gdi = ct.WinDLL("gdi32", use_last_error=True)
        gdi.CreateCompatibleDC.argtypes = [wt.HDC]
        gdi.CreateCompatibleDC.restype = wt.HDC
        gdi.CreateDIBSection.argtypes = [
            wt.HDC, ct.c_void_p, wt.UINT, ct.POINTER(ct.c_void_p), wt.HANDLE, wt.DWORD
        ]
        gdi.CreateDIBSection.restype = wt.HBITMAP
        gdi.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
        gdi.SelectObject.restype = wt.HGDIOBJ
        gdi.DeleteObject.argtypes = [wt.HGDIOBJ]
        gdi.DeleteDC.argtypes = [wt.HDC]
        _user.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]

    def _dimensions(self):
        rect = wt.RECT()
        if not _user.GetWindowRect(self.hwnd, ct.byref(rect)):
            raise ReadUnavailable(_GONE)
        return _size(rect.right - rect.left, rect.bottom - rect.top)

    def grab(self):
        from struct import pack

        w, h = self._dimensions()
        # Top-down 32-bit BI_RGB DIB in a memory DC, never a screen region.
        header = pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        data = ct.c_void_p()
        dc = self.gdi.CreateCompatibleDC(None)
        if not dc:
            raise ct.WinError(ct.get_last_error())
        bitmap = original = None
        try:
            bitmap = self.gdi.CreateDIBSection(dc, header, 0, ct.byref(data), None, 0)
            if not bitmap or not data.value:
                raise ct.WinError(ct.get_last_error())
            original = self.gdi.SelectObject(dc, bitmap)
            if not original or not _user.PrintWindow(self.hwnd, dc, 2):  # PW_RENDERFULLCONTENT
                raise ct.WinError(ct.get_last_error())
            self.gdi.GdiFlush()
            if (w, h) != self._dimensions():
                raise ReadUnavailable(_RESIZING)
            return (w, h), ct.string_at(data, 4 * w * h)
        finally:
            if original:
                self.gdi.SelectObject(dc, original)
            if bitmap:
                self.gdi.DeleteObject(bitmap)
            self.gdi.DeleteDC(dc)

    def close(self):
        pass  # No resources survive a call.


def _open(hwnd: int):
    if sys.getwindowsversion().build < 18362:
        return _PrintWindow(hwnd)
    try:
        from winrt.windows.graphics.capture import GraphicsCaptureSession
        from winrt.windows.graphics.capture.interop import create_for_window
    except ModuleNotFoundError:
        return _PrintWindow(hwnd)
    if not GraphicsCaptureSession.is_supported():
        raise ReadUnavailable("当前系统或策略不支持窗口采集")
    # A failed or denied WGC request must not switch to another backend.
    try:
        item = create_for_window(hwnd)
    except PermissionError as exc:
        if getattr(exc, "winerror", None) in (-2147024891, 0x80070005):
            raise ReadUnavailable(_WGC_DENIED) from None
        raise
    return _Wgc(item)


def serve(pipe, hwnd: int, owner: tuple[int, int]) -> None:
    """One process per binding. Return only safe errors or a complete BGRA buffer."""
    source = None
    try:
        # Per-monitor v2 for physical Win32 dimensions in this helper alone.
        _user.SetThreadDpiAwarenessContext(-4)
        while pipe.recv_bytes():
            try:
                _check_capture(hwnd, owner)
                if source is None:
                    source = _open(hwnd)
                size, pixels = source.grab()
                _check_capture(hwnd, owner)
            except ReadUnavailable as exc:
                error = str(exc)
            except PermissionError:
                error = _DENIED
            except ImportError:
                error = "缺少窗口采集组件，请安装实时模式依赖"
            except Exception:
                error = "无法读取窗口画面，请检查窗口状态和捕获权限"
            else:
                if pixels is None:
                    pipe.send(None)
                else:
                    pipe.send(size)
                    pipe.send_bytes(pixels)
                continue
            finally:
                pixels = None  # Also discard a frame rejected by the post-check.
            if source is not None:
                with suppress(OSError):
                    source.close()
                source = None
            pipe.send(error)
    except (EOFError, OSError):
        pass
    finally:
        pipe.close()
        if source is not None:
            with suppress(OSError):
                source.close()
