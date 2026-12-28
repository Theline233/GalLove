"""Synchronous snapshots of one bound window. Never samples the desktop."""

from __future__ import annotations

import sys
from time import monotonic
from typing import TYPE_CHECKING

from .types import CaptureDenied, ReadUnavailable

if TYPE_CHECKING:
    from PIL import Image


_START_TIMEOUT = 3.0
_GRAB_TIMEOUT = 1.5


class FrameUnchanged(ReadUnavailable):
    """Active WGC session with no new frame. Only a valid OCR result is reusable."""


def _rgb(size: tuple[int, int], raw: bytes | bytearray | None) -> Image.Image:
    if raw is None:
        raise FrameUnchanged("窗口采集中，暂无新画面")
    from PIL import Image

    w, h = size
    if len(raw) != w * h * 4:
        raise ReadUnavailable("窗口画面不完整，请稍候")
    image = Image.frombytes("RGB", size, raw, "raw", "BGRX")
    # A protected/failed render can still have a normal title bar and frame.
    sample = image.resize(
        (64, 64), Image.Resampling.NEAREST, box=(w * 0.1, h * 0.2, w * 0.9, h * 0.8)
    )
    if max(hi for _, hi in sample.getextrema()) <= 12:
        raise ReadUnavailable("聊天窗口画面为黑屏，请检查窗口和捕获权限")
    return image


class WindowCapture:
    """Use on one reader thread and close when unbinding or pausing.

    A single, on-demand helper owns the native objects and serves one request
    at a time. Even synchronous Win32 rendering or a stalled graphics driver
    can thus be stopped without abandoning a thread inside the main process.
    """

    def __init__(self, hwnd: int):
        if sys.platform != "win32":
            raise ReadUnavailable("窗口采集仅支持 Windows")
        from ._wgc import window_owner

        self._hwnd = hwnd
        self._owner = window_owner(hwnd)
        self._worker = None
        self._pipe = None
        self._closed = False

    def _start(self) -> None:
        from multiprocessing import get_context

        from ._wgc import serve

        ctx = get_context("spawn")
        parent, child = ctx.Pipe()
        worker = ctx.Process(target=serve, args=(child, self._hwnd, self._owner), daemon=True)
        try:
            worker.start()
        except Exception:
            parent.close()
            raise
        finally:
            child.close()
        self._worker, self._pipe = worker, parent

    def _stop(self) -> None:
        if self._worker is None:
            return
        self._pipe.close()  # EOF lets an idle helper release D3D normally.
        self._worker.join(0.15)
        if self._worker.is_alive():
            self._worker.terminate()
            self._worker.join(0.2)
        if not self._worker.is_alive():
            self._worker.close()
            self._worker = self._pipe = None

    def grab(self) -> Image.Image:
        """Return a fresh RGB image or signal FrameUnchanged on a quiet session."""
        if self._closed:
            raise ReadUnavailable("窗口采集已停止")
        from ._wgc import _DENIED, _WGC_DENIED

        self._check_window()
        try:
            deadline = monotonic() + (_START_TIMEOUT if self._worker is None else _GRAB_TIMEOUT)
            if self._worker is None:
                self._start()
            self._pipe.send_bytes(b"grab")
            if not self._pipe.poll(max(0, deadline - monotonic())):
                raise TimeoutError
            reply = self._pipe.recv()
            if reply is None:
                self._check_window()
                raise FrameUnchanged("窗口采集中，暂无新画面")
            if isinstance(reply, str):
                # Only explicit denials require a new user-authorized session.
                if reply in (_WGC_DENIED, _DENIED):
                    raise CaptureDenied(reply)
                raise ReadUnavailable(reply)
            width, height = reply
            if not self._pipe.poll(max(0, deadline - monotonic())):
                raise TimeoutError
            raw = self._pipe.recv_bytes(width * height * 4)
        except TimeoutError:
            self._stop()
            raise ReadUnavailable("窗口采集超时，请检查聊天窗口是否响应") from None
        except (EOFError, OSError, RuntimeError, ValueError, AssertionError):
            self._stop()
            raise ReadUnavailable("窗口采集进程不可用，请重新绑定") from None
        self._check_window()
        return _rgb((width, height), raw)

    def _check_window(self) -> None:
        from ._wgc import check_window

        try:
            check_window(self._hwnd, self._owner)
        except ReadUnavailable:
            self._stop()  # Never leave an active session reading a hidden window.
            raise

    def close(self) -> None:
        self._closed = True
        self._stop()
