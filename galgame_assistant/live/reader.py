"""Read a *single* pre-validated window. Never fall back to a desktop rectangle."""

from __future__ import annotations

from contextlib import suppress
from time import monotonic

from PIL import Image, ImageChops

from .capture import FrameUnchanged
from .types import CaptureDenied, ChatLine, ReadUnavailable
from .uia import HistoryVisible


class WindowReader:
    def __init__(self, hwnd: int, mode: str = "auto", *, granted_capture=None):
        if mode not in ("auto", "uia", "ocr"):
            raise ValueError("Unknown reader mode")
        self.hwnd = hwnd
        self.mode = mode
        self.source = ""
        self._granted_capture = granted_capture
        self._uia = self._capture = self._vision = None
        self._last_frame: Image.Image | None = None
        self._last_lines: tuple[ChatLine, ...] = ()
        self._last_size: tuple[int, int] | None = None
        self._waiting_reason = ""
        self._try_uia_after = 0.0
        self._hidden = False

    def _read_uia(self) -> tuple[ChatLine, ...]:
        if self._uia is None:
            from .uia import UiaReader

            self._uia = UiaReader(self.hwnd)
        return self._uia.read()

    def _read_ocr(self) -> tuple[ChatLine, ...]:
        if self._capture is None:
            from .capture import WindowCapture

            self._capture = self._granted_capture() if self._granted_capture else WindowCapture(self.hwnd)
        if self._vision is None:
            from .vision import VisionReader

            self._vision = VisionReader()

        try:
            image = self._capture.grab()
        except FrameUnchanged:
            # Only an active, unchanged frame following a successful read
            # counts as quiet time. Never reuse a result across an error.
            if self._last_frame is not None and self.source == "OCR":
                return self._last_lines
            raise ReadUnavailable(self._waiting_reason or "正在等待第一幅聊天画面") from None
        # Skip expensive recognition on an idle frame. Compare with the last
        # *recognized* frame, so small incremental changes cannot accumulate unseen.
        preview = image.convert("L").reduce(3)
        if self._last_size == image.size and self._last_frame is not None:
            difference = ImageChops.difference(preview, self._last_frame)
            if sum(difference.histogram()[12:]) < 4:
                return self._last_lines
        lines = self._vision.read(image)
        self._last_lines, self._last_frame, self._last_size = lines, preview, image.size
        return lines

    def _drop_capture(self) -> None:
        if self._capture is not None:
            with suppress(Exception):
                self._capture.close()
            self._capture = None
        self._last_frame = self._last_size = None
        self._last_lines = ()
        self._waiting_reason = ""

    def read(self, hidden: bool) -> tuple[ChatLine, ...]:
        if hidden and not self._hidden:
            # A minimized window can yield the same frozen image indefinitely.
            self._drop_capture()
            self._try_uia_after = 0.0
        self._hidden = hidden
        try_accessible = (self._granted_capture is None and self.source != "OCR"
                          and monotonic() >= self._try_uia_after)
        if self.mode != "ocr" and (hidden or self.mode == "uia" or try_accessible):
            try:
                lines = self._read_uia()
            except HistoryVisible:
                # Both readers would see the same old viewport.
                raise
            except (ReadUnavailable, ImportError) as exc:
                if self.mode == "uia" and not hidden:
                    if isinstance(exc, ImportError):
                        raise ReadUnavailable("未安装读屏组件，请安装实时模式依赖") from exc
                    raise
                self._try_uia_after = monotonic() + 15
            else:
                self._drop_capture()
                self.source = "UIA"
                return lines

        if hidden:
            raise ReadUnavailable("微信未提供后台文字，请还原独立聊天。")

        try:
            lines = self._read_ocr()
        except PermissionError as exc:
            raise CaptureDenied("Windows 未允许读取，请在系统选择器中授权") from exc
        except ImportError as exc:
            raise ReadUnavailable("缺少本地识别组件，请安装实时模式依赖") from exc
        except ReadUnavailable as exc:
            self.source = ""
            self._waiting_reason = str(exc)
            self._last_frame = self._last_size = None
            self._last_lines = ()
            raise
        self._waiting_reason = ""
        self.source = "OCR"
        return lines

    def close(self) -> None:
        self._drop_capture()
        for part in (self._vision, self._uia):
            if part is not None:
                with suppress(Exception):
                    part.close()
        self._vision = self._uia = None
