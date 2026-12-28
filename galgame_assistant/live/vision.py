"""Read a single independent chat window, without retaining pixels or messages."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .types import ChatLine, ReadUnavailable

if TYPE_CHECKING:
    from PIL import Image


class VisionReader:
    """Create, read and close on the same background thread."""

    def __init__(self) -> None:
        try:
            from ._ocr_layout import read_chat
            from ._ocr_windows import WindowsOCR

            self._read_chat = read_chat
            self._ocr = WindowsOCR()
        except ReadUnavailable:
            raise
        except ImportError:
            raise ReadUnavailable("缺少本机识别组件，请安装实时模式依赖") from None
        except Exception:
            raise ReadUnavailable("无法启动 Windows 简体中文识别") from None

    def read(self, image: Image.Image) -> tuple[ChatLine, ...]:
        if self._ocr is None:
            raise ReadUnavailable("本机文字识别已停止")
        try:
            return self._read_chat(image, self._ocr)
        except ReadUnavailable:
            raise
        except Exception:
            # Never expose a backend exception, captured text or local path.
            raise ReadUnavailable("本机识别暂时不可用") from None

    def close(self) -> None:
        if self._ocr is not None:
            self._ocr.close()
            self._ocr = None
