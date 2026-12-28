"""Verify that real Windows readers reach the reply generator, using only test data."""

from __future__ import annotations

import importlib.util
import os
import time
import unittest
from multiprocessing import get_context
from unittest.mock import Mock, patch

from galgame_assistant.live import session
from galgame_assistant.live.windows import ChatTarget
from galgame_assistant.models import AppSettings


@unittest.skipUnless(os.name == "nt", "native Windows readers")
class LivePipelineTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(session, "validate_target", return_value=object()))
        self.store = Mock()

    def begin(self, hwnd, mode):
        target = ChatTarget(hwnd, 12, "虚构标题", "ChatWnd", 4)
        self.live = session.LiveSession(session.Binding(target, mode, demo=True), AppSettings(), self.store)
        self.live.interval = 0.12
        self.live.recovery_interval = 0.15
        self.live.flow.stream.quiet_seconds = 0.18
        self.live.start()
        self.addCleanup(self.stop_session)
        self.until("watching")
        self.assertIsNone(self.live.view.result)

    def stop_session(self):
        self.live.stop()
        self.live.join(timeout=5)
        self.assertFalse(self.live.is_alive())
        self.store.add_message.assert_not_called()
        self.store.get_recent_messages.assert_not_called()

    def until(self, phase, incoming=""):
        end = time.monotonic() + 8
        while time.monotonic() < end:
            view = self.live.view
            if view.phase == phase:
                if not incoming:
                    return
                if view.result and view.result.detected_her_message == incoming:
                    self.assertEqual(len(view.result.options), 4)
                    return
            time.sleep(0.03)
        self.fail(f"Never reached {phase}: {self.live.view!r}")

    @unittest.skipUnless(importlib.util.find_spec("comtypes"), "requires comtypes")
    def test_occluded_and_minimized_uia_to_suggestions(self):
        from test_live_uia_native import _fake_chat

        ctx = get_context("spawn")
        parent, child = ctx.Pipe()
        fixture = ctx.Process(target=_fake_chat, args=(child,), daemon=True)
        fixture.start()
        child.close()

        def stop_fixture():
            if fixture.is_alive():
                parent.send("quit")
                fixture.join(2)
            if fixture.is_alive():
                fixture.terminate()
                fixture.join(2)
            parent.close()
            fixture.close()

        self.addCleanup(stop_fixture)
        self.assertTrue(parent.poll(8))
        self.begin(parent.recv(), "uia")
        for action, expected in [("cover", "遮挡后新增"), ("minimize", "最小化后新增")]:
            parent.send(action)
            self.assertTrue(parent.poll(4) and parent.recv())
            self.until("result", expected)
            self.assertEqual(self.live.view.source, "UIA")

    def test_synthetic_pixels_to_ocr_batch_to_suggestions(self):
        from test_live_vision import ChatWindow, _WINDOWS_OCR

        if not _WINDOWS_OCR:
            self.skipTest("requires Windows OCR and fixture font")
        picture = ChatWindow(scale=1.5)
        picture.bubble("me", 100, "好啊，几点出发")
        capture = Mock()
        capture.grab.return_value = picture.image.copy()
        self.enterContext(patch("galgame_assistant.live.capture.WindowCapture", return_value=capture))
        self.enterContext(patch.object(session, "is_background_only", return_value=False))
        self.begin(15, "ocr")
        picture.bubble("her", 188, "今晚一起吃饭好吗？")
        picture.bubble("her", 265, "哈哈哈哈")
        capture.grab.return_value = picture.image.copy()
        self.until("result", "今晚一起吃饭好吗？\n哈哈哈哈")
        self.assertEqual(self.live.view.source, "OCR")
        picture.bubble("me", 350, "好")
        capture.grab.return_value = picture.image.copy()
        self.until("watching")
