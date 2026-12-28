from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from PIL import Image

from galgame_assistant.live.capture import FrameUnchanged
from galgame_assistant.live.reader import WindowReader
from galgame_assistant.live.types import ChatLine, ReadUnavailable
from galgame_assistant.live.uia import HistoryVisible


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.reader = WindowReader(83)
        self.addCleanup(self.reader.close)
        self.uia = self.reader._uia = Mock()
        self.uia.read.return_value = (ChatLine("her", "你还在路上吗"),)

    def test_uia_and_minimized_uia_need_no_pixels(self):
        with patch.object(self.reader, "_read_ocr") as ocr:
            self.assertEqual(self.reader.read(False), self.uia.read.return_value)
            self.assertEqual(self.reader.read(True), self.uia.read.return_value)
            self.assertEqual(self.reader.source, "UIA")
            ocr.assert_not_called()

    def test_history_is_a_hard_stop_not_a_fallback(self):
        self.uia.read.side_effect = HistoryVisible("回到底部")
        with patch.object(self.reader, "_read_ocr") as ocr, self.assertRaises(HistoryVisible):
            self.reader.read(False)
        ocr.assert_not_called()

    def test_ocr_is_sticky_when_uia_unavailable_but_hidden_window_never_uses_it(self):
        self.uia.read.side_effect = ReadUnavailable("控件缺失")
        sample = (ChatLine("me", "好"),)
        with patch.object(self.reader, "_read_ocr", return_value=sample) as ocr:
            self.assertEqual(self.reader.read(False), sample)
            self.assertEqual(self.reader.source, "OCR")
            self.assertEqual(self.reader.read(False), sample)
            self.uia.read.assert_called_once()
            with self.assertRaisesRegex(ReadUnavailable, "还原"):
                self.reader.read(True)
            self.assertEqual(ocr.call_count, 2)
            self.uia.read.side_effect = None
            self.assertEqual(self.reader.read(True), self.uia.read.return_value)
            self.assertEqual(self.reader.source, "UIA")

    def test_ocr_ignores_idle_frames_but_a_new_bubble_is_read(self):
        self.reader.mode = "ocr"
        capture = self.reader._capture = Mock()
        vision = self.reader._vision = Mock()
        first = Image.new("RGB", (540, 800), "#ededed")
        next_frame = first.copy()
        next_frame.paste("white", (50, 280, 220, 312))
        capture.grab.side_effect = [first, first.copy(), next_frame]
        answer = (ChatLine("her", "好呀"),)
        vision.read.side_effect = [(), answer]
        self.assertEqual(self.reader.read(False), ())
        self.assertEqual(self.reader.read(False), ())
        self.assertEqual(self.reader.read(False), answer)
        self.assertEqual(vision.read.call_count, 2)
        with self.assertRaises(ReadUnavailable):
            self.reader.read(True)
        capture.close.assert_called_once()
        self.uia.read.assert_not_called()
        self.reader.close()
        vision.close.assert_called_once()
        self.uia.close.assert_called_once()

    def test_uia_only_never_captures(self):
        self.reader.mode = "uia"
        self.uia.read.side_effect = ReadUnavailable("读不到")
        with patch.object(self.reader, "_read_ocr") as ocr, self.assertRaisesRegex(ReadUnavailable, "读不到"):
            self.reader.read(False)
        ocr.assert_not_called()

    def test_no_reuse_after_history_error_or_incomplete_frame(self):
        self.reader.mode = "ocr"
        capture = self.reader._capture = Mock()
        vision = self.reader._vision = Mock()
        first, other = (Image.new("RGB", (540, 800), color) for color in ("white", "gray"))
        idle = FrameUnchanged("无变化")
        capture.grab.side_effect = [idle, first, idle, other, idle, first]
        valid = (ChatLine("her", "刚才的来信"),)
        vision.read.side_effect = [valid, ReadUnavailable("必须回到底部"), valid]
        with self.assertRaisesRegex(ReadUnavailable, "第一幅"):
            self.reader.read(False)
        self.assertEqual(self.reader.read(False), valid)
        self.assertEqual(self.reader.read(False), valid)
        for _ in range(2):
            with self.assertRaisesRegex(ReadUnavailable, "必须回到底部"):
                self.reader.read(False)
        self.assertEqual(self.reader.read(False), valid)
        self.assertEqual(vision.read.call_count, 3)
