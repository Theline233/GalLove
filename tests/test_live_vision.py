"""Only in-memory fictional windows. No window enumeration, capture or clipboard."""

from __future__ import annotations

import importlib.util
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw, ImageFont

from galgame_assistant.live.types import ChatLine, ReadUnavailable
from galgame_assistant.live.vision import VisionReader


_NUMPY = importlib.util.find_spec("numpy") is not None
_FONT = os.name == "nt" and (Path(os.environ["WINDIR"]) / "Fonts/msyh.ttc").is_file()
_WINDOWS_OCR = _FONT and _NUMPY and importlib.util.find_spec("winrt") is not None


class ChatWindow:
    """A complete window with splitters, toolbar and an editable input pane."""

    def __init__(self, dark=False, scale=1.0, width=540, composer=516, lines=True, height=680):
        self.scale = scale
        self.width = width
        self.composer = composer
        self.background = "#161616" if dark else "#f5f5f5"
        self.received = "#303030" if dark else "#ffffff"
        self.sent = "#57b561" if dark else "#95ec69"
        self.ink = "#eeeeee" if dark else "#111111"
        self.image = Image.new("RGB", self.coords(width, height), self.background)
        self.draw = ImageDraw.Draw(self.image)
        self.dark = dark
        self.font = ImageFont.truetype("msyh.ttc", self.px(16))
        self.label(16, 19, "虚构的窗口标题")
        if lines:
            for y in (61, composer):
                self.draw.rectangle(
                    self.coords(0, y, width, y + 1), "#333333" if dark else "#dedede"
                )
        for x in (22, 56, 90, 124):
            self.draw.ellipse(self.coords(x, composer + 12, x + 16, composer + 28), outline=self.ink)
        self.label(16, composer + 45, "还在编辑的草稿")
        self.label(width - 68, height - 35, "发送")

    def px(self, value):
        return round(value * self.scale)

    def coords(self, *values):
        return tuple(map(self.px, values))

    def label(self, x, y, text, fill=None):
        self.draw.text(self.coords(x, y), text, font=self.font, fill=fill or self.ink)

    def bubble(self, role, y, text, *, avatar=True, width=None, gap=68, fill=None, tail=True):
        lines = text.split("\n")
        w = width or round(max(self.font.getlength(line) for line in lines) / self.scale) + 24
        h = 40 + 23 * (len(lines) - 1)
        own = role == "me"
        x = self.width - gap - w if own else gap
        color = fill or (self.sent if own else self.received)
        if avatar:
            ax = self.width - 56 if own else 16
            self.draw.rounded_rectangle(self.coords(ax, y, ax + 39, y + 39), self.px(5), "#4685c8")
            self.label(ax + 10, y + 8, "我" if own else "她", "white")
        if tail:
            edge = x + w if own else x
            point = edge + 6 if own else edge - 6
            self.draw.polygon(
                [self.coords(edge, y + 13), self.coords(point, y + 19), self.coords(edge, y + 25)],
                color,
            )
        self.draw.rounded_rectangle(self.coords(x, y, x + w, y + h), self.px(6), color)
        for i, line in enumerate(lines):
            self.label(x + 12, y + 8 + i * 23, line, "#111111" if own else self.ink)

    def face(self, x, y):
        """Draw an emoji in a reserved space, without a color font dependency."""
        self.draw.ellipse(self.coords(x, y, x + 14, y + 14), "#ffbf18", outline="#ee8d10")
        for dx in (4, 9):
            self.draw.ellipse(self.coords(x + dx, y + 4, x + dx + 1, y + 6), "#301a0e")
        self.draw.arc(self.coords(x + 3, y + 6, x + 11, y + 11), 0, 180, "#472803", width=2)


@unittest.skipUnless(_NUMPY, "requires live-mode numpy")
class VisionLayoutTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.backend.recognize.return_value = ""
        self.backend.line.return_value = "测试内容"
        with patch("galgame_assistant.live._ocr_windows.WindowsOCR", return_value=self.backend):
            self.reader = VisionReader()
        self.addCleanup(self.reader.close)

    def test_window_without_readable_structure_is_not_an_empty_chat(self):
        for color in ("white", "black", "#eeeeee"):
            with self.subTest(color=color), self.assertRaises(ReadUnavailable):
                self.reader.read(Image.new("RGB", (500, 600), color))
        self.backend.recognize.assert_not_called()

    def test_close_and_safe_errors(self):
        self.reader.close()
        self.reader.close()
        self.backend.close.assert_called_once()
        with self.assertRaises(ReadUnavailable):
            self.reader.read(Image.new("RGB", (400, 600)))
        with patch("galgame_assistant.live._ocr_windows.WindowsOCR", side_effect=OSError("private")):
            with self.assertRaises(ReadUnavailable) as error:
                VisionReader()
        self.assertNotIn("private", str(error.exception))

    @unittest.skipUnless(_FONT, "Windows fixture font")
    def test_empty_and_resized_composer_with_bubble_shaped_draft(self):
        window = ChatWindow(composer=185)
        window.bubble("her", 420, "草稿不是来信")
        self.assertEqual(self.reader.read(window.image), ())
        self.backend.recognize.assert_not_called()
        self.backend.line.assert_not_called()
        window.bubble("me", 110, "只读到这一条")
        self.assertEqual(self.reader.read(window.image), (ChatLine("me", "测试内容"),))
        self.backend.line.assert_called_once()

    @unittest.skipUnless(_FONT, "Windows fixture font")
    def test_missing_dividers_and_mixed_signals_stop(self):
        no_dividers = ChatWindow(lines=False)
        no_dividers.bubble("her", 110, "这条不确定")
        with self.assertRaises(ReadUnavailable):
            self.reader.read(no_dividers.image)
        for side in ("her", "me"):
            window = ChatWindow()
            window.bubble("her", 100, "这条是旧的")
            wrong = window.sent if side == "her" else window.received
            window.bubble(side, 200, "无法确定方向", fill=wrong)
            with self.subTest(side=side), self.assertRaises(ReadUnavailable):
                self.reader.read(window.image)

    @unittest.skipUnless(_FONT, "Windows fixture font")
    def test_bottom_cut_off_and_ambiguous_center_are_not_new_messages(self):
        for role in ("her", "me"):
            for y in (494, 506):
                window = ChatWindow()
                window.bubble("her", 125, "这是旧内容")
                footer = window.image.crop((0, 516, 540, 680))
                window.bubble(role, y, "不完整的消息")
                window.image.paste(footer, (0, 516))
                with self.subTest(role=role, y=y), self.assertRaises(ReadUnavailable):
                    self.reader.read(window.image)
        window = ChatWindow()
        window.bubble("her", 105, "方向不明确", width=404, avatar=False, tail=False)
        with self.assertRaises(ReadUnavailable):
            self.reader.read(window.image)

    @unittest.skipUnless(_FONT, "Windows fixture font")
    def test_narrow_window_hover_color_and_white_avatars(self):
        window = ChatWindow(width=345)
        window.bubble("her", 110, "今晚一起吃饭好吗？", fill="#ececec")
        window.bubble("me", 205, "没问题")
        for x, y in ((16, 110), (289, 205)):
            window.draw.rounded_rectangle((x, y, x + 39, y + 39), 5, "white")
            window.label(x + 10, y + 8, "人")
        self.assertEqual([line.role for line in self.reader.read(window.image)], ["her", "me"])

    @unittest.skipUnless(_FONT, "Windows fixture font")
    def test_scrollbar_above_bottom_and_history_tip_pause(self):
        window = ChatWindow()
        window.bubble("her", 412, "一条旧消息")
        history = window.image.copy()
        ImageDraw.Draw(history).rectangle((532, 160, 537, 230), "#aaaaaa")
        with self.assertRaisesRegex(ReadUnavailable, "底部"):
            self.reader.read(history)
        window.draw.rectangle((532, 439, 537, 508), "#aaaaaa")
        self.assertEqual(self.reader.read(window.image)[-1].role, "her")
        for hint in ("回 到 最 新", "2 条 新 消 息", "新消息", "回到底部"):
            self.backend.recognize.return_value = hint
            with self.subTest(hint=hint), self.assertRaisesRegex(ReadUnavailable, "底部"):
                self.reader.read(window.image)

    @unittest.skipUnless(_FONT, "Windows fixture font")
    def test_ocr_error_or_blank_latest_never_returns_stale_tail(self):
        window = ChatWindow()
        window.bubble("her", 100, "之前的消息")
        window.bubble("me", 180, "最新自己发的")
        for failure in ("", OSError("private")):
            self.backend.line.reset_mock()
            self.backend.line.side_effect = [failure, "旧消息"]
            with self.assertRaisesRegex(ReadUnavailable, "最新") as error:
                self.reader.read(window.image)
            self.backend.line.assert_called_once()
            self.assertNotIn("private", str(error.exception))

    @unittest.skipUnless(_FONT, "Windows fixture font")
    def test_skip_one_bad_old_bubble_only_with_preceding_anchor(self):
        w = ChatWindow()
        w.bubble("her", 205, "无法辨认")
        w.bubble("her", 305, "新消息")
        self.backend.line.side_effect = ["新消息", ""]
        with self.assertRaisesRegex(ReadUnavailable, "历史"):
            self.reader.read(w.image)
        w.bubble("me", 105, "锚点")
        self.backend.line.side_effect = ["新消息", ReadUnavailable("private"), "锚点"]
        self.assertEqual(self.reader.read(w.image), (
            ChatLine("me", "锚点"), ChatLine("her", "新消息")
        ))
        self.backend.line.side_effect = ["新消息", "锚点", ""]
        self.assertEqual(self.reader.read(w.image), (
            ChatLine("her", "锚点"), ChatLine("her", "新消息")
        ))

    @unittest.skipUnless(_FONT, "Windows fixture font")
    def test_incomplete_latest_bubble_and_unknown_tail_block_the_page(self):
        w = ChatWindow()
        w.bubble("her", 105, "旧消息")
        w.bubble("me", 205, "第一行\n最后一行")
        self.backend.line.side_effect = ["第一行", ""]
        with self.assertRaisesRegex(ReadUnavailable, "最新.*片段"):
            self.reader.read(w.image)
        w.bubble("her", 340, "颜色不明确", fill="#e487ac")
        with self.assertRaisesRegex(ReadUnavailable, "最新.*片段"):
            self.reader.read(w.image)

    @unittest.skipUnless(_FONT, "Windows fixture font")
    def test_short_reply_keeps_only_source_words_even_when_labels_are_wrong(self):
        from galgame_assistant.live._ocr_windows import WindowsOCR

        def word(text, x, width):
            return SimpleNamespace(text=text, bounding_rect=SimpleNamespace(x=x, width=width))

        ocr = WindowsOCR.__new__(WindowsOCR)
        ocr._limit = 10000
        words = [word("误", 52, 32), word("好", 88, 32), word("错", 124, 32)]
        ocr._result = Mock(return_value=SimpleNamespace(lines=[SimpleNamespace(words=words)]))
        self.assertEqual(ocr.line(Image.new("L", (32, 32))), "好")
        words.pop(1)
        self.assertEqual(ocr._read_row(Image.new("L", (32, 32)), 32, True), "")


@unittest.skipUnless(_WINDOWS_OCR, "requires Windows, PyWinRT and Microsoft YaHei")
class NativeOCRTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.worker = ThreadPoolExecutor(max_workers=1)
        cls.addClassCleanup(cls.worker.shutdown)
        try:
            cls.reader = cls.worker.submit(VisionReader).result()
        except ReadUnavailable as exc:
            if "先安装 Windows" in str(exc):
                raise unittest.SkipTest("requires installed zh-CN OCR") from None
            raise
        cls.addClassCleanup(lambda: cls.worker.submit(cls.reader.close).result())

    def read(self, window):
        return self.worker.submit(self.reader.read, window.image).result(timeout=12)

    def test_repeated_four_glyphs_150_percent_scale(self):
        # Reproduces a 614 x 648 logical window. At 21 px, four 哈 glyphs
        # occupy an 83 x 19 ink rectangle that bare Windows OCR ignores.
        for dark, px in ((False, 21), (True, 23), (False, 24), (True, 27)):
            with self.subTest(dark=dark, font_px=px):
                w = ChatWindow(dark, 1.5, width=614, height=648, composer=490)
                self.assertEqual(w.image.size, (921, 972))
                w.bubble("me", 200, "下午在门口见")
                w.font = ImageFont.truetype("msyh.ttc", px)
                w.bubble("her", 387, "哈哈哈哈")
                self.assertEqual(self.read(w), (
                    ChatLine("me", "下午在门口见"), ChatLine("her", "哈哈哈哈")
                ))

    def test_short_small_and_wrapped_text_with_punctuation(self):
        for px, messages in (
            (12, ["嗯", "好。", "在吗？", "一", "今晚吃什么", "明天去公园好吗？\n嗯"]),
            (14, ["好", "在吗", "想你了", "你还好吗", "在干嘛呢", "明天去公园好吗？\n哈哈哈哈"]),
            (21, ["嗯", "嘿嘿嘿嘿", "哈哈哈哈哈", "在吗？", "嗨！", "今晚一起吃饭好吗？\n好"]),
            (24, ["？", "！", "？？", "。", "...", "……"]),
        ):
            with self.subTest(font_px=px):
                w = ChatWindow(scale=1.5, width=614, height=648, composer=490)
                w.font = ImageFont.truetype("msyh.ttc", px)
                for i, text in enumerate(messages):
                    w.bubble("her", 84 + i * 64, text)
                self.assertEqual(self.read(w), tuple(ChatLine("her", text) for text in messages))

    def test_mixed_emoji_keeps_words_and_emoji_only_tail_does_not_replay(self):
        for dark in (False, True):
            w = ChatWindow(dark, 1.5, width=614, height=648, composer=490)
            w.font = ImageFont.truetype("msyh.ttc", 21)
            w.bubble("her", 110, "好呀　")
            w.face(108, 121)
            w.bubble("her", 215, "前面　后面")
            w.face(108, 226)
            expected = (ChatLine("her", "好呀"), ChatLine("her", "前面后面"))
            self.assertEqual(self.read(w), expected)
            w.bubble("her", 315, "　")
            w.face(80, 326)
            with self.assertRaisesRegex(ReadUnavailable, "最新"):
                self.read(w)
            w.bubble("her", 395, "哈哈哈哈")
            self.assertEqual(self.read(w), (*expected, ChatLine("her", "哈哈哈哈")))

    def test_full_window_light_and_dark_multiple_dpi(self):
        for dark, scale in ((False, 1), (True, 1.25), (False, 1.5), (True, 2)):
            with self.subTest(dark=dark, scale=scale):
                window = ChatWindow(dark=dark, scale=scale)
                window.label(240, 83, "15:36", "#999999")
                window.bubble("her", 124, "今晚一起吃饭好吗？")
                window.bubble("me", 193, "好啊，几点出发")
                window.bubble("her", 266, "六点在门口见\n我来接你")
                window.bubble("her", 359, "哈哈")
                window.bubble("me", 431, "好")
                self.assertEqual(self.read(window), (
                    ChatLine("her", "今晚一起吃饭好吗？"),
                    ChatLine("me", "好啊，几点出发"),
                    ChatLine("her", "六点在门口见\n我来接你"),
                    ChatLine("her", "哈哈"),
                    ChatLine("me", "好"),
                ))

    def test_long_wrapped_outgoing_bubble_with_short_final_row_on_left(self):
        window = ChatWindow(width=470)
        window.bubble("her", 100, "晚上一起去公园散步吧", avatar=False, tail=False)
        window.bubble("me", 200, "我今天晚上要先回家吃饭然后再去公园\n好吗", avatar=False, tail=False)
        lines = self.read(window)
        self.assertEqual([line.role for line in lines], ["her", "me"])
        self.assertIn("回家吃饭", lines[-1].text)
        self.assertTrue(lines[-1].text.endswith("\n好吗"))

    def test_empty_then_repeated_traffic_with_rounded_composer(self):
        window = ChatWindow(lines=False)
        window.draw.rectangle((0, 0, 540, 61), "white")
        window.label(16, 16, "模拟对话标题")
        window.draw.rounded_rectangle((14, 475, 525, 668), 12, "white")
        window.label(32, 492, "工具栏")
        window.label(32, 542, "这一行是草稿")
        self.assertEqual(self.read(window), ())
        expected = []
        for y, role, text in (
            (141, "her", "下午一起去公园吗"),
            (211, "me", "没有问题"),
            (281, "her", "明天下午见"),
            (352, "her", "明天下午见"),
        ):
            window.bubble(role, y, text)
            expected.append(ChatLine(role, text))
            self.assertEqual(self.read(window), tuple(expected))

    def test_real_history_notice_stops_recognition(self):
        window = ChatWindow()
        window.bubble("her", 170, "这是一条历史消息")
        window.draw.rounded_rectangle((383, 445, 538, 486), 15, "white")
        window.label(405, 454, "回到最新消息", "#07864a")
        with self.assertRaisesRegex(ReadUnavailable, "底部"):
            self.read(window)
