"""Opt-in Win32 smoke tests. Set GALLOVE_TEST_CAPTURE=1 on a Windows desktop.

Only fixtures created here are used. Nothing is saved.
"""

from __future__ import annotations

import os
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch

from galgame_assistant.live import _wgc
from galgame_assistant.live.capture import FrameUnchanged, WindowCapture, _rgb
from galgame_assistant.live.types import CaptureDenied, ReadUnavailable


def _compatibility_fixture(pipe, hwnd, owner):
    # Exercise the compatibility backend in isolation, not as a retry of
    # a refused WGC call. This process only receives our fixture's HWND.
    with patch.object(_wgc, "_open", _wgc._PrintWindow):
        _wgc.serve(pipe, hwnd, owner)


@unittest.skipUnless(
    sys.platform == "win32" and os.environ.get("GALLOVE_TEST_CAPTURE") == "1",
    "requires opt-in synthetic Windows fixtures",
)
class _GuiTest(unittest.TestCase):
    def setUp(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        self.app = QApplication.instance() or QApplication([])
        self.wait = QTest.qWait
        self.thread = ThreadPoolExecutor(1)
        self.addCleanup(self.thread.shutdown)

    def call(self, fn, *args):
        job = self.thread.submit(fn, *args)
        deadline = time.monotonic() + 6
        while not job.done() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.004)
        return job.result(timeout=0)


class OwnWindowTests(_GuiTest):
    def setUp(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QWidget

        super().setUp()

        def window(x, y, width, height, color):
            flags = Qt.Window | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus
            widget = QWidget(None, flags | Qt.WindowStaysOnTopHint)
            self.addCleanup(widget.close)
            widget.setAttribute(Qt.WA_ShowWithoutActivating)
            widget.setGeometry(x, y, width, height)
            widget.setStyleSheet(f"background-color: {color}")
            widget.show()
            return widget

        self.target = window(65, 85, 232, 136, "#fe4400")
        self.cover = window(55, 75, 252, 156, "#1133ee")
        self.wait(150)
        self.reader = self.call(WindowCapture, int(self.target.winId()))
        self.addCleanup(self.call, self.reader.close)

    def check_capture(self):
        def assert_covered():
            self.assertTrue(self.cover.geometry().contains(self.target.geometry()))
            center = self.target.mapToGlobal(self.target.rect().center())
            self.assertIs(self.app.widgetAt(center), self.cover)

        assert_covered()
        initial = self.call(self.reader.grab)
        self.assertEqual(initial.mode, "RGB")
        ratio = self.target.devicePixelRatioF()
        self.assertEqual(initial.size, (round(232 * ratio), round(136 * ratio)))
        self.assertEqual(initial.getpixel((40, 40)), (254, 68, 0))
        same = self.call(self.reader.grab)
        self.assertEqual(initial.tobytes(), same.tobytes())
        self.target.setStyleSheet("background-color: #20b070")
        self.wait(100)
        assert_covered()
        changed = self.call(self.reader.grab)
        self.assertEqual(changed.getpixel((40, 40)), (32, 176, 112))
        self.target.resize(204, 120)
        self.wait(100)
        assert_covered()
        resized = self.call(self.reader.grab)
        self.assertEqual(resized.size, (round(204 * ratio), round(120 * ratio)))
        self.target.showMinimized()
        self.wait(100)
        with self.assertRaisesRegex(ReadUnavailable, "最小化"):
            self.call(self.reader.grab)
        self.target.showNormal()
        self.wait(200)
        self.assertEqual(self.call(self.reader.grab).getpixel((40, 40)), (32, 176, 112))
        self.target.destroy()
        with self.assertRaisesRegex(ReadUnavailable, "重新绑定"):
            self.call(self.reader.grab)
        self.call(self.reader.close)
        self.assertIsNone(self.reader._worker)

    def test_printwindow_compatibility(self):
        with patch.object(_wgc, "serve", _compatibility_fixture):
            self.check_capture()


class OrdinaryWindowTests(_GuiTest):
    def test_wgc_titled_resizable_background_window(self):
        import ctypes as ct
        from ctypes import wintypes as wt

        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QWidget

        try:
            import winrt.windows.graphics.capture.interop  # noqa: F401
        except ImportError:
            self.skipTest("WGC interop is not installed")
        if sys.getwindowsversion().build < 18362:
            self.skipTest("CreateForWindow requires Windows 10 1903 or later")

        # Like a detached chat: a normal, focusable, titled window, shown
        # without activation and moved to the back without touching other HWNDs.
        target = QWidget(None, Qt.Window)
        self.addCleanup(target.close)
        target.setWindowTitle("GalLove · 虚构对话测试")
        target.setFocusPolicy(Qt.StrongFocus)
        target.setAttribute(Qt.WA_ShowWithoutActivating)
        target.setGeometry(90, 100, 480, 400)
        target.setStyleSheet("background-color: #fe4400")
        target.show()
        target.lower()
        self.wait(200)
        hwnd = int(target.winId())
        style = ct.WinDLL("user32").GetWindowLongW
        style.argtypes = [wt.HWND, ct.c_int]
        style.restype = wt.LONG
        caption_resize = 0x00C00000 | 0x00040000  # WS_CAPTION | WS_THICKFRAME
        excluded = 0x08000000 | 0x80 | 0x08  # WS_EX_NOACTIVATE | TOOLWINDOW | TOPMOST
        self.assertEqual(style(hwnd, -16) & caption_resize, caption_resize)
        self.assertEqual(style(hwnd, -20) & excluded, 0)
        self.assertFalse(target.isActiveWindow())
        self.assertTrue(target.isEnabled())

        reader = self.call(WindowCapture, hwnd)
        self.addCleanup(self.call, reader.close)
        try:
            first = self.call(reader.grab)
        except CaptureDenied as exc:
            if str(exc) == _wgc._WGC_DENIED:
                self.skipTest("CreateForWindow denied ordinary titled HWND (0x80070005)")
            raise
        self.assertEqual(first.mode, "RGB")
        center = (first.width // 2, first.height // 2)
        self.assertEqual(first.getpixel(center), (254, 68, 0))
        target.setStyleSheet("background-color: #20b070")
        self.wait(300)
        self.assertEqual(self.call(reader.grab).getpixel(center), (32, 176, 112))


class VisualTests(_GuiTest):
    def test_wgc_static_and_update_on_in_memory_visual(self):
        # This tests the real WGC/D3D frame path even on a machine that
        # disallows capturing HWNDs. No visible window or display is involved.
        try:
            from winrt.windows.foundation import AsyncStatus
            from winrt.windows.foundation.numerics import Vector2
            from winrt.windows.graphics.capture import GraphicsCaptureItem
            from winrt.windows.system.interop import create_dispatcher_queue_controller
            from winrt.windows.ui import Color
            from winrt.windows.ui.composition import Compositor
        except ImportError:
            self.skipTest("optional PyWinRT Composition test packages not installed")

        queue = create_dispatcher_queue_controller()
        try:
            with Compositor() as compositor, closing(compositor.create_sprite_visual()) as visual:
                visual.size = Vector2(346, 211)
                visual.brush = compositor.create_color_brush(Color(255, 245, 64, 12))
                compositor.request_commit_async()
                item = GraphicsCaptureItem.create_from_visual(visual)
                source = self.call(_wgc._Wgc, item)
                try:
                    def read():
                        return _rgb(*self.call(source.grab))

                    frame = read()
                    self.assertEqual(frame.size, (346, 211))
                    self.assertEqual(frame.getpixel((30, 30)), (245, 64, 12))
                    running = source._running
                    stamp = source._last_stamp
                    for _ in range(3):
                        self.wait(220)
                        with self.assertRaises(FrameUnchanged):
                            read()
                    self.assertEqual(source._last_stamp, stamp)

                    # Leave the consumer idle for more than a pool's capacity
                    # and make sure it gets the newest, not the oldest, frame.
                    for red in range(20, 32):
                        visual.brush = compositor.create_color_brush(Color(255, red, 70, 140))
                        compositor.request_commit_async()
                        self.wait(70)
                    self.wait(300)
                    self.assertEqual(read().getpixel((30, 30)), (31, 70, 140))
                    self.assertGreater(source._last_stamp, stamp)

                    visual.size = Vector2(312, 193)
                    visual.brush = compositor.create_color_brush(Color(255, 16, 120, 200))
                    compositor.request_commit_async()
                    self.wait(250)
                    frame = read()
                    self.assertEqual(frame.size, (312, 193))
                    self.assertEqual(frame.getpixel((30, 30)), (16, 120, 200))
                    self.assertIs(source._running, running)

                    # Expire only the timers, leaving real D3D capture intact.
                    for field, seconds in (
                        ("_last_copy", _wgc._IDLE_REFRESH),
                        ("_last_poll", _wgc._RESUME_GAP),
                    ):
                        stamp = source._last_stamp
                        setattr(source, field, getattr(source, field) - seconds)
                        refreshed = read()
                        self.assertEqual(refreshed.size, frame.size)
                        self.assertEqual(refreshed.tobytes(), frame.tobytes())
                        self.assertGreater(source._last_stamp, stamp)
                        self.assertIs(source._running, running)

                    visual.close()
                    self.wait(250)
                    with self.assertRaisesRegex(ReadUnavailable, "关闭"):
                        read()
                    self.assertIsNone(source._running)
                finally:
                    self.call(source.close)
                    del source, item
        finally:
            shutdown = queue.shutdown_queue_async()
            deadline = time.monotonic() + 2
            while shutdown.status == AsyncStatus.STARTED and time.monotonic() < deadline:
                self.wait(5)
            self.assertEqual(shutdown.status, AsyncStatus.COMPLETED)
