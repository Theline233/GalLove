"""Synchronous Windows.Media.Ocr adapter. The caller owns one worker apartment."""

from __future__ import annotations

import re

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .types import ReadUnavailable


# zh-CN can segment a glyph into standalone radicals, especially after scaling.
_FRAGMENT = re.compile(r"[亻氵忄讠扌冂囗刂阝纟]")


class WindowsOCR:
    def __init__(self) -> None:
        from winrt import runtime
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine

        runtime.init_apartment(runtime.ApartmentType.MULTI_THREADED)
        try:
            self._engine = OcrEngine.try_create_from_language(Language("zh-CN"))
            if self._engine is None:
                raise ReadUnavailable("请先安装 Windows 简体中文光学字符识别组件")
            self._limit = OcrEngine.max_image_dimension
        except Exception:
            runtime.uninit_apartment()
            raise

    def close(self) -> None:
        from winrt import runtime

        if self._engine is not None:
            self._engine = None
            runtime.uninit_apartment()

    def _result(self, gray: Image.Image):
        from winrt.windows.foundation import AsyncStatus
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap

        if max(gray.size) > self._limit:
            raise ReadUnavailable("识别区域过大，请缩小独立聊天窗口")
        # PyWinRT projects the bytes buffer directly. No file/clipboard round trip.
        with SoftwareBitmap.create_copy_from_buffer(
            gray.tobytes(), BitmapPixelFormat.GRAY8, *gray.size
        ) as bitmap:
            operation = self._engine.recognize_async(bitmap)
            if operation.wait(3.0) != AsyncStatus.COMPLETED:
                operation.cancel()
                raise ReadUnavailable("本机文字识别未完成")
            return operation.get_results()

    def recognize(self, gray: Image.Image) -> str:
        return "\n".join(line.text.strip() for line in self._result(gray).lines)

    def line(self, ink: Image.Image) -> str:
        """Read one tightly cropped, dark-on-white text row."""
        # The ink of even four identical Han characters can be >4.3 times
        # wider than tall. Repeated glyphs are often invisible to bare zh-CN
        # OCR. Try both with and without a baseline, at different glyph scales.
        short = ink.width < ink.height * 6.5
        tiny = short and ink.height <= 14
        attempts = [(32, short), (26, True), (32, not short)]
        if ink.height <= 14:
            # Large magnification can separate strokes of tiny antialiased text.
            attempts[1:1] = [(24, True), (20, True)]
        candidates = set()
        for target, baseline in attempts:
            if tiny and not baseline and candidates:
                break
            text = self._read_row(ink, target, baseline)
            if text and (len(text) == 1 or not _FRAGMENT.search(text)):
                if not tiny or text in candidates:
                    return text
                candidates.add(text)
        if len(candidates) == 1:
            return candidates.pop()
        raise ReadUnavailable("无法辨认文字片段")

    def _read_row(self, ink: Image.Image, target: int, baseline: bool) -> str:
        ratio = min(3.0, target / ink.height, (self._limit - 48) / ink.width)
        size = (round(ink.width * ratio), round(ink.height * ratio))
        if min(size) < 1:
            return ""
        ink = ink.resize(size, Image.Resampling.LANCZOS)
        left = 20
        if baseline:
            font = ImageFont.truetype("msyh.ttc", ink.height)
            left += 2 * ink.height + 4
            row = ImageOps.expand(ink, (left, 20), 255)
            draw = ImageDraw.Draw(row)
            draw.text((20, row.height // 2), "中文", 0, font=font, anchor="lm")
            draw.text((row.width - 20, row.height // 2), "测试", 0, font=font, anchor="rm")
        else:
            row = ImageOps.expand(ink, 20, 255)

        # Keep only words inside the original crop. Never rely on correctly
        # recognizing the two synthetic labels or remove anything by spelling.
        right = left + ink.width
        words = []
        for line in self._result(row).lines:
            for word in line.words:
                rect = word.bounding_rect
                x, end = rect.x, rect.x + rect.width
                if left - 3 <= x and end <= right + 3 and left <= (x + end) / 2 < right:
                    token = word.text
                    # The tiny circle in 。 is sometimes reported as a middle
                    # dot. Only a low, full-size round mark is a sentence stop.
                    if (
                        token == "·" and rect.y > 20 + ink.height * .55
                        and .22 * ink.height < rect.width < .45 * ink.height
                        and .7 * rect.width <= rect.height <= 1.4 * rect.width
                    ):
                        token = "。"
                    words.append((x, end, token))
        words.sort()
        slack = max(3, ink.height // 5)
        if not words or words[0][0] > left + slack or words[-1][1] < right - slack:
            return ""  # The beginning or end of the original row is missing.
        for (_, end, _), (x, _, _) in zip(words, words[1:]):
            if x - end > slack * 2 and row.crop((end + 2, 0, x - 2, row.height)).getextrema()[0] < 128:
                return ""  # Visible glyph between words was dropped.
        text = " ".join(word for _, _, word in words)
        return re.sub(r"(?<=[^\x00-\x7f]) +| +(?=[^\x00-\x7f])", "", text).strip()
