"""Segment a WeChat single-chat window *before* sending any pixels to OCR."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageOps

from ._ocr_windows import WindowsOCR
from .types import ChatLine, ReadUnavailable


_HISTORY = "正在查看历史，请回到聊天底部"
_UNCERTAIN = "暂时无法辨认消息气泡"
_LATEST = "暂时无法辨认最新消息"
_PARTIAL = "最新消息有未识别的片段"
_NO_ANCHOR = "缺少可定位的历史消息"
_HINT = re.compile(r"回到最新|回到底部|返回最新|返回底部|跳至最新|查看新消息|\d+条新消息|^新消息$")


def _runs(active: np.ndarray, gap: int = 0) -> Iterator[tuple[int, int]]:
    """Half-open intervals of marked rows/columns, bridging small holes."""
    indices = np.flatnonzero(active)
    for run in np.split(indices, np.flatnonzero(np.diff(indices) > gap + 1) + 1):
        if run.size:
            yield int(run[0]), int(run[-1]) + 1


def _viewport(gray: np.ndarray) -> tuple[int, int]:
    """Require a physical divider or background change above the composer.

    Both header and input pane can resize independently of the conversation.
    A fixed percentage could expose a multiline draft after the splitter moves.
    """
    height, width = gray.shape
    if width < 240 or height < 220:
        raise ReadUnavailable("请放大独立聊天窗口")
    margin = width // 16
    sample = gray[:, margin:-margin:max(1, width // 180)].astype(np.int16)
    delta = np.diff(sample, axis=0)
    edges = ((delta >= 2).mean(axis=1) > .90) | ((delta <= -2).mean(axis=1) > .90)
    dividers = [(a + 1, b + 1) for a, b in _runs(edges, 5)]
    start = None
    for a, b in dividers:
        if a < 25:  # non-client border / shadow
            continue
        if start is None:
            if a > min(240, height * .30):
                break
            start = b
        elif a - start < 80 and a < height * .25:
            start = b  # separate native and chat title bars
        elif a >= start + 80 and a <= height - 55:
            return start, a
        else:
            break
    raise ReadUnavailable("无法确认标题和输入区，请显示完整独立聊天窗口")


def _has_ink(gray: np.ndarray) -> bool:
    return np.count_nonzero(np.abs(gray.astype(np.int16) - int(np.median(gray))) > 45) > 24


def _check_history(gray: np.ndarray, bg: int, ocr: WindowsOCR) -> None:
    height, width = gray.shape
    # A thin isolated scrollbar thumb ending well above the bottom is positive
    # evidence of history. Do not mistake a right avatar or frame for the thumb.
    edge = min(20, max(10, width // 40))
    right = gray[:, -edge:].astype(np.int16)
    marked = (np.abs(right - bg) >= 16) & (np.abs(right - bg) < 145)
    marked[:, marked.mean(axis=0) > .95] = False  # static window border
    for start, end in _runs(marked.sum(axis=1) >= 2):
        if end - start < 18 or height - end < max(12, height * .025):
            continue
        stripe = marked[start:end].mean(axis=0) > .80
        if 2 <= stripe.sum() <= edge - 2 and not stripe[0]:
            raise ReadUnavailable(_HISTORY)

    # The floating unread counter can be plain text or a pill overlapping a
    # bubble. Search its usual area *inside* the validated message viewport.
    crop = gray[-min(height, max(125, height // 3)):, width // 4:-edge]
    if not _has_ink(crop):
        return
    image = Image.fromarray(crop)
    if bg < 128:
        image = ImageOps.invert(image)
    image = ImageOps.autocontrast(image)
    if image.width < 1500:
        image = image.resize((image.width * 2, image.height * 2), Image.Resampling.BICUBIC)
    for line in ocr.recognize(image).splitlines():
        if _HINT.search("".join(line.split())):
            raise ReadUnavailable(_HISTORY)


def _surfaces(mask: np.ndarray, gray: np.ndarray) -> Iterator[tuple[int, int, int, int, int]]:
    """Project each band onto columns, keeping distinct avatars and bubbles."""
    for top, bottom in _runs(mask.sum(axis=1) >= 10, 1):
        if bottom - top < 18:
            continue
        band = mask[top:bottom]
        for left, right in _runs(band.mean(axis=0) >= .22, 2):
            if right - left < 21:
                continue
            patch = gray[top:bottom, left:right]
            colors = np.bincount(patch[band[:, left:right]], minlength=256)
            surface = int(colors.argmax())
            if colors[surface] < .43 * patch.size:
                continue  # Photos and stickers are not flat text bubbles.
            rows = np.flatnonzero((patch == surface).sum(axis=1) >= (right - left) * .18)
            if rows.size:
                yield left, top + int(rows[0]), right, top + int(rows[-1]) + 1, surface


def _mask_emoji(contrast: np.ndarray, rgb: np.ndarray) -> None:
    """Erase solid colorful emoji, not the thin subpixel fringes on text."""
    r, g, b = np.moveaxis(rgb.astype(np.int16), -1, 0)
    color = np.ptp(rgb, axis=2) >= 75
    color &= (r > g - 15) | (b > g - 15)  # not the green bubble surface
    for y, end in _runs(color.sum(axis=1) >= 3, 1):
        if end - y < 6:
            continue
        for x, right in _runs(color[y:end].sum(axis=0) >= 3, 1):
            if right - x >= 6 and color[y:end, x:right].mean() >= .30:
                # Adjacent Han glyphs may start in the very next column.
                contrast[max(0, y - 1):end + 1, x:right] = 0


def _text_rows(patch: np.ndarray, rgb: np.ndarray, surface: int) -> Iterator[Image.Image]:
    # Exclude rounded corners and tails. Normalize white, charcoal and green
    # surfaces to the same polarity; actual text can be light or dark.
    pad = max(3, min(14, round(.12 * min(patch.shape))))
    contrast = np.abs(patch[pad:-pad, pad:-pad].astype(np.int16) - surface)
    _mask_emoji(contrast, rgb[pad:-pad, pad:-pad])
    ink = contrast >= 45
    if ink.sum() < 4:
        return
    rows = list(_runs(ink.any(axis=1), 1))
    glyph = max(b - a for a, b in rows)
    # Merge detached dots and strokes of one glyph without joining wrapped rows.
    start = rows[0][0]
    # For a single short line, detached strokes (二、三、！、？) may have
    # substantial gaps. Multiline bubbles still need separate final rows.
    limit = max(12, glyph * 1.55)
    if glyph <= 5 and rows[-1][1] - start <= patch.shape[0] * .50:
        limit = max(limit, rows[-1][1] - start)
    for i, (_, end) in enumerate(rows):
        if i + 1 < len(rows) and rows[i + 1][1] - start <= limit:
            continue
        columns = np.flatnonzero(ink[start:end].any(axis=0))
        row = contrast[start:end, columns[0]:columns[-1] + 1]
        levels = np.clip(row.astype(np.float32) * (255 / int(row.max())), 0, 255)
        image = Image.fromarray(255 - levels.astype(np.uint8))
        # A tiny low punctuation mark cropped to a square looks like a "0" to
        # OCR. Preserve its position relative to the surrounding line height.
        em = max(glyph, round(patch.shape[0] * .36) if len(rows) == 1 else 0)
        if image.height < em * .38 and columns.size == image.width:
            # A single horizontal stroke belongs in the middle, a full stop
            # near the bottom. Avoid blowing either up to full character size.
            pad_y = em - image.height
            below = pad_y // 2 if image.width >= 3 * image.height else 0
            image = ImageOps.expand(image, (0, pad_y - below, 0, below), 255)
        yield image
        if i + 1 < len(rows):
            start = rows[i + 1][0]


def _read_row(image: Image.Image, ocr: WindowsOCR) -> str:
    # For standalone ellipses count regularly spaced dot components. At common
    # DPI settings their entire height is 2–4 px, below the OCR detection limit.
    if image.height <= 8 and image.width > 3 * image.height:
        dots = list(_runs((np.asarray(image) < 180).any(axis=0)))
        if len(dots) in (3, 6):
            spacing = np.diff([a for a, _ in dots])
            regular = spacing.max() - spacing.min() <= 1
            if regular and all(.4 * image.height <= b - a <= 1.6 * image.height for a, b in dots):
                if spacing.max() < image.height * 3:
                    return "..." if len(dots) == 3 else "……"
                if 3 * image.height <= spacing.min() <= 5 * image.height:
                    return "。" * len(dots)
    return ocr.line(image).strip()


@dataclass(frozen=True)
class _Bubble:
    left: int
    top: int
    right: int
    bottom: int
    surface: int
    role: str


def _bubbles(rgb: np.ndarray, gray: np.ndarray, bg: int) -> Iterator[_Bubble]:
    height, width = gray.shape
    r, g, b = np.moveaxis(rgb.astype(np.int16), -1, 0)
    green = (g >= 75) & (g - r >= 22) & (g - b >= 18)
    neutral = (np.maximum(np.maximum(r, b), g) - np.minimum(np.minimum(r, b), g) <= 12)
    if bg >= 180:
        # A hovered white bubble can be slightly darker than the chat surface.
        neutral &= (gray >= 212) & (np.abs(gray.astype(np.int16) - bg) >= 3)
    else:
        neutral &= (gray >= bg + 4) & (gray <= 100)

    for role, mask in (("her", neutral), ("me", green)):
        for left, top, right, bottom, surface in _surfaces(mask, gray):
            w, h = right - left, bottom - top
            if top <= 3 or h < 18:
                continue  # An older bubble clipped at the top is not an anchor.
            near, far = (left, width - right) if role == "her" else (width - right, left)
            if min(near, far) < h * .9 and .78 < w / h < 1.22:
                continue  # Avatar square, even if mostly white with a glyph.
            if w < width * .5 and abs(near - far) < width * .05:
                continue  # Centered time and system notices.
            if min(near, far) > width * .34:
                continue
            # A *whole* neutral bubble must be anchored left and a green bubble
            # right. Never attribute a long wrapped line by its text midpoint.
            certain = near + 5 < far and bottom < height and near <= max(105, min(240, h * 3))
            yield _Bubble(left, top, right, bottom, surface, role if certain else "")


def _read_bubbles(
    rgb: np.ndarray, gray: np.ndarray, bg: int, ocr: WindowsOCR
) -> tuple[ChatLine, ...]:
    boxes = sorted(_bubbles(rgb, gray, bg), key=lambda b: b.bottom, reverse=True)
    if not boxes:
        raise ReadUnavailable(_LATEST)

    # A new unclassified card/sticker below the last text bubble must not
    # expose the preceding bubble as the latest message. Ignore centered dates.
    inset = max(10, gray.shape[1] // 35)
    tail = gray[boxes[0].bottom + 12:, inset:-inset]
    side = tail.shape[1] // 3
    for part in (tail[:, :side], tail[:, -side:]):
        occupied = np.abs(part.astype(np.int16) - bg) >= 4
        if (occupied.sum(axis=1) >= 12).sum() >= 8:
            raise ReadUnavailable(_PARTIAL)

    # Decode the newest candidate first. A bad older bubble is skippable only
    # if at least one readable predecessor remains for the stream to align.
    lines: list[ChatLine] = []
    skipped = False
    for i, box in enumerate(boxes):
        overlap = (i > 0 and boxes[i - 1].top < box.bottom) or (
            i + 1 < len(boxes) and boxes[i + 1].bottom > box.top
        )
        area = np.s_[box.top:box.bottom, box.left:box.right]
        rows = []
        try:
            if overlap or not box.role:
                raise ReadUnavailable(_UNCERTAIN)
            rows = list(_text_rows(gray[area], rgb[area], box.surface))
            text = [_read_row(row, ocr) for row in rows]
            if not text or not all(text):
                raise ReadUnavailable(_UNCERTAIN)
        except (ReadUnavailable, OSError):
            if i == 0:
                raise ReadUnavailable(_PARTIAL if len(rows) > 1 else _LATEST) from None
            skipped = True
            continue
        lines.append(ChatLine(box.role, "\n".join(text)))
    if skipped and len(lines) < 2:
        raise ReadUnavailable(_NO_ANCHOR)
    return tuple(reversed(lines))


def read_chat(image: Image.Image, ocr: WindowsOCR) -> tuple[ChatLine, ...]:
    if image.mode != "RGB":
        raise ReadUnavailable("无法读取聊天画面")
    full = np.asarray(image.convert("L"))
    start, end = _viewport(full)
    gray = full[start:end]
    width = image.width
    inset = max(8, width // 40)
    # Side gutters usually remain uncovered even for a viewport-filling message.
    gutters = gray[:, [inset, -inset]]
    bg = int(np.bincount(gutters.ravel()).argmax())
    if bg < 8 or 95 < bg < 180:
        raise ReadUnavailable(_UNCERTAIN)
    _check_history(gray, bg, ocr)
    # A partially visible last bubble can be too short to reach segmentation,
    # or its cut-off glyphs can look like different words. Ignore only a
    # full-width separator; never return the preceding (possibly stale) page.
    border = gray[-6:, inset:-inset].astype(np.int16)
    occupied = (np.abs(border - bg) >= 3).sum(axis=1)
    if np.any((occupied > 16) & (occupied < border.shape[1] * .95)):
        raise ReadUnavailable("最新消息片段不完整，请回到聊天底部")
    if np.all(gray[:, inset:-inset] == bg):
        if _has_ink(full[:start, inset:-inset]) and _has_ink(full[end + 3:, inset:-inset]):
            return ()
        raise ReadUnavailable("无法确认空白会话")

    body = np.asarray(image.crop((0, start, width, end)))
    return _read_bubbles(body, gray, bg, ocr)
