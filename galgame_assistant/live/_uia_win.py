"""Read-only UI Automation client for the isolated worker."""

from __future__ import annotations

import os
import re
import sys

from .types import ChatLine, ReadUnavailable
from .uia import HistoryVisible


_TEXT_ITEM = "mmui::ChatTextItemView"
_LIST_NAMES = {"消息", "訊息", "messages"}
_NO_LIST = "微信暂未提供可读的消息列表"
_NO_MESSAGE = "暂未读到可靠的文字消息"
_NO_SIDE = "暂时无法判断消息方向"
_HISTORY = "正在查看历史消息，请回到聊天底部"
_STAMP = re.compile(r"(?:(?:今天|昨天|前天|星期[一二三四五六日]|周[一二三四五六日])\s*)?"
                    r"(?:上午|下午|晚上|凌晨|中午)?\s*\d{1,2}:\d{2}")


def _elements(array):
    if array:
        for index in range(array.Length):
            yield array.GetElement(index)


def _descendants(row):
    for child in _elements(row.GetCachedChildren()):
        yield child
        yield from _descendants(child)


def _text(value: str | None) -> str:
    return (value or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def _side(area, left: float, right: float) -> str | None:
    # Absolute screen coordinates can be negative, especially when minimized.
    # Require both a nearby edge AND significant asymmetry. Whole-row bounds
    # with a scrollbar on one side are not a bubble.
    width = area.right - area.left
    a, b = left - area.left, area.right - right
    if (not 0 < right - left <= 0.80 * width
            or not -0.02 * width <= min(a, b) <= 0.24 * width
            or abs(a - b) < 0.16 * width):
        return None
    return "her" if a < b else "me"


def _at_bottom(scroll) -> None:
    if scroll.CurrentVerticallyScrollable:
        percent = scroll.CurrentVerticalScrollPercent
        if 0 <= percent < 99.9999:
            raise HistoryVisible(_HISTORY)
        if not 99.9999 <= percent <= 100:
            raise ReadUnavailable(_NO_MESSAGE)


class Client:
    def __init__(self):
        # Only the worker owns this COM apartment and these client timeouts.
        sys.coinit_flags = 0  # COINIT_MULTITHREADED
        from comtypes import client

        dll = os.path.join(os.environ["SystemRoot"], "System32", "UIAutomationCore.dll")
        u = self.u = client.GetModule(dll)
        api = self.api = client.CreateObject(u.CUIAutomation8, interface=u.IUIAutomation2)
        api.ConnectionTimeout = 500
        api.TransactionTimeout = 850

        # Get structure first. Request names and child geometry only for rows
        # in the selected message list, never for the whole window or editor.
        meta = self.meta = api.CreateCacheRequest()
        meta.TreeFilter = api.RawViewCondition
        for prop in (u.UIA_ProcessIdPropertyId, u.UIA_ControlTypePropertyId,
                     u.UIA_ClassNamePropertyId, u.UIA_BoundingRectanglePropertyId):
            meta.AddProperty(prop)
        self.row_cache = meta.Clone()
        self.row_cache.TreeScope = u.TreeScope_Subtree
        self.row_cache.AddProperty(u.UIA_NamePropertyId)
        self.row_cache.AddProperty(u.UIA_AutomationIdPropertyId)

    def _messages(self, root, pid: int, legacy: bool):
        api, u = self.api, self.u
        condition = api.CreateAndCondition(
            api.CreatePropertyCondition(u.UIA_ProcessIdPropertyId, pid),
            api.CreatePropertyCondition(u.UIA_ControlTypePropertyId, u.UIA_ListControlTypeId),
        )
        lists = root.FindAll(u.TreeScope_Descendants, condition)
        matches = []
        for box in _elements(lists):
            name = _text(box.CurrentName).casefold()
            key = (box.CurrentAutomationId or "").rsplit(".", 1)[-1]
            if (name in _LIST_NAMES or (not name and key == "chat_message_list")
                    or (legacy and lists.Length == 1 and not name and not key)):
                matches.append(box)
        if len(matches) != 1:
            raise ReadUnavailable(_NO_LIST)
        return matches[0]

    def _check_position(self, box, bars) -> None:
        u = self.u
        pattern = box.GetCurrentPattern(u.UIA_ScrollPatternId)
        if pattern:
            _at_bottom(pattern.QueryInterface(u.IUIAutomationScrollPattern))
        for bar in bars:
            if bar.CurrentOrientation != u.OrientationType_Vertical:
                continue
            pattern = bar.GetCurrentPattern(u.UIA_RangeValuePatternId)
            if pattern:
                values = pattern.QueryInterface(u.IUIAutomationRangeValuePattern)
                if values.CurrentValue < values.CurrentMaximum:
                    raise HistoryVisible(_HISTORY)

    def _range_side(self, row, text: str, area) -> str | None:
        # Some providers expose a text range but no child bubble or avatar.
        pattern = row.GetCurrentPattern(self.u.UIA_TextPatternId)
        if not pattern:
            return None
        doc = pattern.QueryInterface(self.u.IUIAutomationTextPattern).DocumentRange
        if _text(doc.GetText(-1)) != text:
            return None
        coords = doc.GetBoundingRectangles()  # x, y, width, height per line
        if not coords or len(coords) % 4:
            return None
        left = min(coords[::4])
        right = max(x + w for x, w in zip(coords[::4], coords[2::4]))
        return _side(area, left, right)

    def _line(self, item, area, legacy: bool) -> ChatLine | None:
        u = self.u
        row = item.BuildUpdatedCache(self.row_cache)
        if (row.CachedControlType != item.CachedControlType
                or row.CachedClassName != item.CachedClassName
                or row.CachedProcessId != item.CachedProcessId):
            raise ReadUnavailable(_NO_MESSAGE)
        text = _text(row.CachedName)
        if not text or (legacy and text.startswith(("[图片]", "[视频]", "[语音]", "[文件]"))):
            return None
        bounds = row.CachedBoundingRectangle
        sides = set()
        if not legacy:
            sides.add(_side(area, bounds.left, bounds.right))
        for child in _descendants(row):
            kind = child.CachedControlType
            if child.CachedProcessId != row.CachedProcessId or kind in (
                u.UIA_EditControlTypeId, u.UIA_WindowControlTypeId, u.UIA_ListControlTypeId
            ):
                raise ReadUnavailable(_NO_MESSAGE)
            rect = child.CachedBoundingRectangle
            if rect.bottom <= bounds.top or rect.top >= bounds.bottom:
                continue
            if not legacy and kind == u.UIA_TextControlTypeId and _text(child.CachedName) == text:
                sides.add(_side(area, rect.left, rect.right))
                continue
            # 3.x: the named square button at a row edge is the sender avatar.
            # 4.x: arbitrary action buttons (e.g. resend) are not sender proof.
            marker = f"{child.CachedClassName} {child.CachedAutomationId}".casefold()
            avatar = any(tag in marker for tag in ("avatar", "headimg", "headimage"))
            if legacy and kind == u.UIA_ButtonControlTypeId and _text(child.CachedName):
                avatar = True
            w, h = rect.right - rect.left, rect.bottom - rect.top
            gap = min(rect.left - area.left, area.right - rect.right)
            if (avatar and w >= 16 and 0.8 * h <= w <= 1.25 * h
                    and gap <= 0.14 * (area.right - area.left)):
                sides.add(_side(area, rect.left, rect.right))
        sides.discard(None)
        if not sides and not legacy:
            side = self._range_side(row, text, area)
            if side:
                sides.add(side)
        if not sides and legacy and (_STAMP.fullmatch(text) or "撤回了一条消息" in text):
            return None
        if len(sides) != 1:
            raise ReadUnavailable(_NO_SIDE)
        # Runtime IDs describe recyclable UI rows, not messages.
        return ChatLine(sides.pop(), text)

    def read(self, hwnd: int, pid: int) -> tuple[ChatLine, ...]:
        u = self.u
        root = self.api.ElementFromHandle(hwnd)
        if not root or root.CurrentNativeWindowHandle != hwnd or root.CurrentProcessId != pid:
            raise ReadUnavailable(_NO_LIST)
        legacy = root.CurrentClassName == "ChatWnd"
        box = self._messages(root, pid, legacy)
        children = box.FindAllBuildCache(u.TreeScope_Children, self.api.RawViewCondition, self.meta)
        bars, rows = [], []
        for item in _elements(children):
            kind = item.CachedControlType
            if item.CachedProcessId != pid:
                raise ReadUnavailable(_NO_LIST)
            if kind == u.UIA_ScrollBarControlTypeId:
                bars.append(item)
            elif kind == u.UIA_ListItemControlTypeId:
                rows.append(item)
            else:
                raise ReadUnavailable(_NO_LIST)

        self._check_position(box, bars)
        area = box.CurrentBoundingRectangle
        if area.right <= area.left or area.bottom <= area.top:
            raise ReadUnavailable(_NO_LIST)
        if not rows:
            # An empty/inaccessible UIA subtree alone is not an empty chat.
            grid = box.GetCurrentPattern(u.UIA_GridPatternId)
            if grid and grid.QueryInterface(u.IUIAutomationGridPattern).CurrentRowCount == 0:
                return ()
            raise ReadUnavailable(_NO_MESSAGE)

        lines = []
        last_top = area.bottom
        for item in reversed(rows[-32:]):
            rect = item.CachedBoundingRectangle
            if rect.bottom <= rect.top or rect.right <= rect.left:
                raise ReadUnavailable(_NO_MESSAGE)
            if rect.bottom <= area.top:
                break
            if rect.bottom > area.bottom + max(2, (area.bottom - area.top) * 0.015):
                raise HistoryVisible(_HISTORY)
            if rect.top >= last_top:
                raise ReadUnavailable(_NO_MESSAGE)
            last_top = rect.top
            line = None
            if legacy or item.CachedClassName == _TEXT_ITEM:
                line = self._line(item, area, legacy)
            if line:
                lines.append(line)
            elif not lines:
                # An unsupported latest row must not expose a stale previous tail.
                raise ReadUnavailable(_NO_MESSAGE)
        if not lines:
            raise ReadUnavailable(_NO_MESSAGE)
        self._check_position(box, bars)
        return tuple(reversed(lines))
