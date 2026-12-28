"""Read one already-bound chat. All UI Automation calls live in a killable worker."""

from __future__ import annotations

import os

from .types import ChatLine, ReadUnavailable


class HistoryVisible(ReadUnavailable):
    """The selected list is not at the bottom. OCR would see the same history."""


def _owner(hwnd: int) -> int:
    import ctypes
    from ctypes import wintypes

    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return pid.value


def _serve(pipe, hwnd: int, pid: int) -> None:
    # This module can be imported by the UI process without initializing COM.
    from ._uia_win import Client

    client = None
    with pipe:
        try:
            while pipe.recv_bytes():
                try:
                    if client is None:
                        client = Client()
                    result = client.read(hwnd, pid)
                except ReadUnavailable as exc:
                    result = exc
                except ImportError:
                    result = ReadUnavailable("缺少读屏组件，请安装实时模式依赖")
                except Exception:
                    # COM diagnostics may contain paths, titles or message text.
                    result = ReadUnavailable("微信暂未提供可读的消息列表")
                pipe.send(result)
                del result
        except (EOFError, OSError):
            return


class UiaReader:
    """Synchronous, single-caller reader. The owner validates the binding."""

    _startup_timeout = 2.5
    _read_timeout = 1.25

    def __init__(self, hwnd: int):
        if os.name != "nt" or not isinstance(hwnd, int) or not 0 < hwnd <= 0xFFFFFFFF:
            raise ReadUnavailable("需要有效的 Windows 独立聊天窗口")
        self._hwnd = hwnd
        self._pid = _owner(hwnd)
        if not self._pid:
            raise ReadUnavailable("绑定的聊天窗口已失效")
        self._closed = False
        self._process = self._pipe = None

    def _start(self) -> None:
        from multiprocessing import get_context

        context = get_context("spawn")
        parent, child = context.Pipe()
        with child:
            process = context.Process(
                target=_serve, args=(child, self._hwnd, self._pid), daemon=True
            )
            try:
                process.start()
            except Exception:
                parent.close()
                raise
        self._pipe, self._process = parent, process

    def _stop(self, *, force: bool) -> None:
        process = self._process
        if process is None:
            return
        self._pipe.close()
        self._pipe = self._process = None
        if not force:
            process.join(0.15)
        if process.is_alive():
            process.terminate()
            process.join(0.2)
        if not process.is_alive():
            process.close()

    def read(self) -> tuple[ChatLine, ...]:
        if self._closed or _owner(self._hwnd) != self._pid:
            raise ReadUnavailable("绑定的聊天窗口已失效")
        try:
            timeout = self._read_timeout
            if self._process is None:
                self._start()
                timeout = self._startup_timeout
            self._pipe.send_bytes(b"read")
            if not self._pipe.poll(timeout):
                self._stop(force=True)
                raise ReadUnavailable("微信读屏超时，稍后重试")
            result = self._pipe.recv()
        except ReadUnavailable:
            raise
        except Exception:
            self._stop(force=True)
            raise ReadUnavailable("微信读屏服务暂不可用") from None
        if isinstance(result, ReadUnavailable):
            raise result
        return result

    def close(self) -> None:
        self._closed = True
        self._stop(force=False)
