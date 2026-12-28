"""Synthetic UIA nodes only. No COM client or real windows are accessed here."""

from __future__ import annotations

import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock

from galgame_assistant.live._uia_win import Client, _at_bottom
from galgame_assistant.live.types import ChatLine, ReadUnavailable
from galgame_assistant.live.uia import HistoryVisible, UiaReader


def _rect(x, y, w, h):
    return NS(left=x, top=y, right=x + w, bottom=y + h)


def _array(*elements):
    return NS(Length=len(elements), GetElement=elements.__getitem__)


def _row(text, x=0, y=100, w=600, *, kind="listitem", name="mmui::ChatTextItemView",
         children=(), pattern=None):
    row = NS(
        CachedName=text,
        CachedProcessId=8,
        CachedControlType=kind,
        CachedClassName=name,
        CachedAutomationId="",
        CachedBoundingRectangle=_rect(x, y, w, 40),
        GetCachedChildren=lambda: _array(*children),
        GetCurrentPattern=lambda _: pattern,
    )
    row.BuildUpdatedCache = lambda _: row
    return row


def _client(*items, legacy=False, name="消息", key="", grid=None, scroll=None):
    # The only entry point is ElementFromHandle, not the desktop or focus.
    box = NS(
        CurrentName=name,
        CurrentAutomationId=key,
        CurrentBoundingRectangle=_rect(0, 0, 600, 400),
        FindAllBuildCache=lambda *_: _array(*items),
        GetCurrentPattern=lambda pattern: {"grid": grid, "scroll": scroll}.get(pattern),
    )
    root = NS(
        CurrentClassName="ChatWnd" if legacy else "mmui::ChatWindow",
        CurrentNativeWindowHandle=7,
        CurrentProcessId=8,
        FindAll=lambda *_: _array(box),
    )
    client = Client.__new__(Client)
    client.api = NS(
        ElementFromHandle=lambda _: root,
        RawViewCondition=True,
        CreateAndCondition=lambda *_: True,
        CreatePropertyCondition=lambda *_: True,
    )
    client.u = NS(
        UIA_ListItemControlTypeId="listitem", UIA_ScrollBarControlTypeId="scrollbar",
        UIA_ListControlTypeId="list", UIA_EditControlTypeId="edit",
        UIA_WindowControlTypeId="window", UIA_TextControlTypeId="text",
        UIA_ButtonControlTypeId="button", UIA_GridPatternId="grid",
        UIA_ScrollPatternId="scroll", UIA_TextPatternId="textrange",
        UIA_ProcessIdPropertyId="pid", UIA_ControlTypePropertyId="type",
        IUIAutomationGridPattern=None, IUIAutomationScrollPattern=None,
        IUIAutomationTextPattern=None, TreeScope_Descendants=4, TreeScope_Children=2,
    )
    client.meta = client.row_cache = None
    return client


class UiaSnapshotTests(unittest.TestCase):
    def test_named_list_and_path_id_preserve_order_repeats_and_text(self):
        rows = (
            _row("她：还是原话", 395, 10, 160),
            _row("昨天下午 2:33", y=60, name="mmui::ChatItemView"),
            _row("我：明天\r\n早点见", 50, 120, 230),
            _row("我：明天\r\n早点见", 50, 180, 230),
        )
        for name, key in (("訊息", ""), ("Messages", ""), ("", "a.b.chat_message_list")):
            with self.subTest(name=name, key=key):
                result = _client(*rows, name=name, key=key).read(7, 8)
                self.assertEqual(result, (
                    ChatLine("me", "她：还是原话"),
                    ChatLine("her", "我：明天\n早点见"),
                    ChatLine("her", "我：明天\n早点见"),
                ))

    def test_full_rows_require_evidence_and_agreement(self):
        avatar = _row("", 550, 100, 38, kind="image", name="mmui::AvatarView")
        bubble = _row("测试", 60, 100, 180, kind="text", name="QLabel")
        for children, role in (((avatar,), "me"), ((bubble,), "her")):
            row = _row("测试", children=children)
            self.assertEqual(_client(row).read(7, 8), (ChatLine(role, "测试"),))
        button = _row("重试", 550, 100, 35, kind="button", name="Action")
        draft = _row("草稿", 60, 100, 300, kind="edit", name="ChatInputField")
        for children in ((), (button,), (avatar, bubble), (draft, avatar)):
            with self.subTest(children=len(children)), self.assertRaises(ReadUnavailable):
                _client(_row("测试", children=children)).read(7, 8)

    def test_text_range_must_match_the_whole_message(self):
        doc = NS(GetText=lambda _: "甲\n乙", GetBoundingRectangles=lambda: (
            410, 100, 145, 20, 410, 120, 80, 20,
        ))
        pattern = NS(QueryInterface=lambda _: NS(DocumentRange=doc))
        row = _row("甲\n乙", pattern=pattern)
        self.assertEqual(_client(row).read(7, 8), (ChatLine("me", "甲\n乙"),))
        with self.assertRaises(ReadUnavailable):
            _client(_row("甲", pattern=pattern)).read(7, 8)

    def test_legacy_unnamed_chatwnd_requires_named_avatar(self):
        button = _row("虚构头像名", 15, 100, 36, kind="button", name="")
        row = _row("你好", name="", children=(button,))
        self.assertEqual(_client(row, name="", legacy=True).read(7, 8), (ChatLine("her", "你好"),))
        for item in (_row("左侧无头像", 20, 100, 140, name=""),
                     _row("[图片]", name="", children=(button,))):
            with self.assertRaises(ReadUnavailable):
                _client(item, legacy=True).read(7, 8)

    def test_invalid_root_list_or_ambiguous_list_never_fetches_row(self):
        row = _row("不会读这行", 30, 100, 200)
        row.BuildUpdatedCache = Mock(side_effect=AssertionError)
        for title in ("会话", "聊天记录", "搜索结果", ""):
            with self.subTest(title=title), self.assertRaises(ReadUnavailable):
                _client(row, name=title).read(7, 8)
        client = _client(row)
        for target in ((6, 8), (7, 9)):
            with self.assertRaises(ReadUnavailable):
                client.read(*target)
        root = client.api.ElementFromHandle(7)
        box = root.FindAll().GetElement(0)
        root.FindAll = lambda *_: _array(box, box)
        with self.assertRaises(ReadUnavailable):
            client.read(7, 8)
        row.BuildUpdatedCache.assert_not_called()

    def test_dont_fall_back_to_previous_row_when_newest_is_unreadable(self):
        previous = _row("之前的消息", 20, 10, 220)
        for item in (
            _row("预览", name="mmui::ChatBubbleItemView"),
            _row("我：不能按前缀猜方向"), _row("居中", 200, 100, 200),
            _row("", 20, 100, 190), _row("草稿", kind="edit"),
        ):
            with self.assertRaises(ReadUnavailable) as caught:
                _client(previous, item).read(7, 8)
            self.assertNotIn("之前的消息", str(caught.exception))
            if item.CachedName:
                self.assertNotIn(item.CachedName, str(caught.exception))

    def test_scroll_and_position_override_otherwise_readable_rows(self):
        good = _row("虚构历史", 30, 100, 150)
        scroll = NS(CurrentVerticallyScrollable=True, CurrentVerticalScrollPercent=72)
        with self.assertRaises(HistoryVisible):
            _client(good, scroll=NS(QueryInterface=lambda _: scroll)).read(7, 8)
        scroll.CurrentVerticalScrollPercent = 100
        _at_bottom(scroll)
        scroll.CurrentVerticallyScrollable = False
        scroll.CurrentVerticalScrollPercent = -1
        _at_bottom(scroll)
        with self.assertRaises(HistoryVisible):
            _client(_row("在视口下方", 20, 380, 120)).read(7, 8)

    def test_only_explicit_zero_count_is_an_empty_baseline(self):
        count = NS(CurrentRowCount=0)
        grid = NS(QueryInterface=lambda _: count)
        self.assertEqual(_client(grid=grid).read(7, 8), ())
        count.CurrentRowCount = 7
        for client in (_client(), _client(grid=grid)):
            with self.assertRaises(ReadUnavailable):
                client.read(7, 8)

    def test_invalid_handle_cannot_trigger_uia(self):
        with self.assertRaises(ReadUnavailable):
            UiaReader(0)
