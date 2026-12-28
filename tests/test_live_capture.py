from __future__ import annotations

import sys
import time
import unittest
from unittest.mock import MagicMock, Mock, call, patch

from PIL import Image

from galgame_assistant.live import _wgc, capture
from galgame_assistant.live.types import CaptureDenied, ReadUnavailable


def _blocked_worker(pipe, hwnd, owner):
    # Simulate a synchronous rendering API which never returns in time.
    pipe.recv_bytes()
    time.sleep(10)


class PixelTests(unittest.TestCase):
    def test_channel_order_orientation_and_static_pixels(self):
        data = bytes((60, 30, 90, 255, 255, 0, 0, 0)) * 2
        image = capture._rgb((1, 4), data)
        self.assertEqual(image.mode, "RGB")
        self.assertEqual(image.size, (1, 4))
        self.assertEqual(image.getpixel((0, 0)), (90, 30, 60))
        self.assertEqual(image.getpixel((0, 1)), (0, 0, 255))
        self.assertEqual(capture._rgb(image.size, data).tobytes(), image.tobytes())

    def test_black_render_with_visible_frame_is_rejected(self):
        image = Image.new("RGB", (320, 220), "white")
        image.paste((3, 3, 3), (4, 32, 316, 216))
        with self.assertRaisesRegex(ReadUnavailable, "黑屏"):
            capture._rgb(image.size, image.tobytes("raw", "BGRX"))
        with self.assertRaisesRegex(ReadUnavailable, "不完整"):
            capture._rgb((16, 16), b"")

    def test_bounds_before_allocating(self):
        self.assertEqual(_wgc._size(3840, 2160), (3840, 2160))
        for size in ((0, 100), (100, -1), (65536, 16), (8192, 4096)):
            with self.subTest(size=size), self.assertRaises(ReadUnavailable):
                _wgc._size(*size)


class SessionTests(unittest.TestCase):
    def test_latest_frame_only_and_release_after_close(self):
        pool = Mock()
        older, latest, pending, late = (Mock() for _ in range(4))
        pool.try_get_next_frame.side_effect = [older, latest, pending, late]
        frames = _wgc._LatestFrame()
        frames.arrive(pool, None)
        frames.arrive(pool, None)
        older.close.assert_called_once()
        self.assertIs(frames.take(0), latest)
        self.assertIsNone(frames.take(0))
        latest.close.assert_not_called()
        latest.close()
        frames.arrive(pool, None)
        frames.close()
        frames.arrive(pool, None)
        pending.close.assert_called_once()
        late.close.assert_called_once()
        with self.assertRaisesRegex(ReadUnavailable, "关闭"):
            frames.take(0)

    def test_first_frame_timeout_does_not_signal_no_change_or_leave_session(self):
        item = Mock()
        item.size.width, item.size.height = 480, 380
        capture_module = MagicMock()
        pool = capture_module.Direct3D11CaptureFramePool.create_free_threaded.return_value
        pool.__enter__.return_value = pool
        session = pool.create_capture_session.return_value
        session.__enter__.return_value = session
        modules = {
            "winrt.windows.graphics.directx": Mock(),
            "winrt.windows.graphics.directx.direct3d11.interop": Mock(),
            "winrt.windows.graphics.capture": capture_module,
        }
        with (
            patch.dict(sys.modules, modules),
            patch.object(sys, "getwindowsversion", return_value=Mock(build=26100), create=True),
            patch.object(_wgc, "_FRAME_TIMEOUT", 0.01),
        ):
            source = _wgc._Wgc(item)
            with self.assertRaisesRegex(ReadUnavailable, "及时") as exc:
                source.grab()
            self.assertNotIsInstance(exc.exception, capture.FrameUnchanged)
            self.assertEqual(session.min_update_interval, _wgc._UPDATE_INTERVAL)
            self.assertNotIn("is_border_required", vars(session))
            session.start_capture.assert_called_once()
            pool.remove_frame_arrived.assert_called_once()
            item.remove_closed.assert_called_once()
            session.__exit__.assert_called_once()
            pool.__exit__.assert_called_once()
            source.close()
            source.close()


class CaptureTests(unittest.TestCase):
    def setUp(self):
        # Never look up a real window during the unit tests.
        self.user = Mock()
        self.user.IsIconic.return_value = False
        self.user.IsWindowVisible.return_value = True
        self.enterContext(patch.object(_wgc, "_user", self.user, create=True))
        self.enterContext(patch.object(_wgc, "window_owner", return_value=(10, 20)))
        with patch.object(capture.sys, "platform", "win32"):
            self.capture = capture.WindowCapture(123)
        self.addCleanup(self.capture.close)

    def test_reused_hwnd_minimized_and_hidden_do_not_start_a_capture(self):
        with patch.object(self.capture, "_start") as start:
            self.user.IsIconic.return_value = True
            with self.assertRaisesRegex(ReadUnavailable, "最小化"):
                self.capture.grab()
            self.user.IsIconic.return_value = False
            self.user.IsWindowVisible.return_value = False
            with self.assertRaisesRegex(ReadUnavailable, "隐藏"):
                self.capture.grab()
            with patch.object(_wgc, "window_owner", return_value=(10, 21)):
                with self.assertRaisesRegex(ReadUnavailable, "重新绑定"):
                    self.capture.grab()
            start.assert_not_called()

    def test_recheck_after_transfer_and_never_replay_a_good_image(self):
        pipe = self.capture._pipe = Mock()
        self.capture._worker = Mock()
        self.capture._worker.is_alive.return_value = False
        pipe.recv.return_value = (2, 2)
        pipe.recv_bytes.return_value = b"\x22\x11\xcc\xff" * 4
        first = self.capture.grab()
        self.assertEqual(first.getpixel((1, 1)), (204, 17, 34))
        pipe.recv.return_value = None
        with self.assertRaises(capture.FrameUnchanged):
            self.capture.grab()
        self.assertEqual(pipe.recv_bytes.call_count, 1)
        pipe.recv.return_value = (2, 2)
        self.user.IsIconic.side_effect = [False, True]
        with self.assertRaisesRegex(ReadUnavailable, "最小化"):
            self.capture.grab()
        self.assertEqual(pipe.send_bytes.call_count, 3)
        self.assertIsNone(self.capture._worker)
        self.capture.close()
        self.capture.close()
        pipe.close.assert_called_once()
        with self.assertRaisesRegex(ReadUnavailable, "停止"):
            self.capture.grab()

    def test_backend_errors_never_include_native_details(self):
        denied = PermissionError("sensitive")
        denied.winerror = -2147024891  # HRESULT E_ACCESSDENIED from CreateForWindow.
        for failure in (denied, PermissionError("sensitive"), OSError("sensitive")):
            with self.subTest(failure=type(failure)):
                pipe = Mock()
                pipe.recv_bytes.side_effect = [b"grab", b""]
                interop = Mock()
                interop.create_for_window.side_effect = failure
                modules = {
                    "winrt.windows.graphics.capture": Mock(),
                    "winrt.windows.graphics.capture.interop": interop,
                }
                with (
                    patch.object(_wgc, "_check_capture"),
                    patch.object(sys, "getwindowsversion", return_value=Mock(build=26100), create=True),
                    patch.dict(sys.modules, modules),
                    patch.object(_wgc, "_PrintWindow") as compat,
                ):
                    _wgc.serve(pipe, 123, (10, 20))
                interop.create_for_window.assert_called_once_with(123)
                compat.assert_not_called()
                pipe.send.assert_called_once()
                self.assertNotIn("sensitive", pipe.send.call_args.args[0])
                self.assertIn("权限", pipe.send.call_args.args[0])
                if failure is denied:
                    pipe.send.assert_called_once_with(_wgc._WGC_DENIED)
                pipe.send_bytes.assert_not_called()
                # Decode the actual helper reply via the public grab path.
                self.capture._worker = Mock()
                self.capture._worker.is_alive.return_value = False
                self.capture._pipe = Mock()
                self.capture._pipe.recv.return_value = pipe.send.call_args.args[0]
                with self.assertRaises(ReadUnavailable) as result:
                    self.capture.grab()
                self.assertEqual(str(result.exception), pipe.send.call_args.args[0])
                expected = CaptureDenied if isinstance(failure, PermissionError) else ReadUnavailable
                self.assertIs(type(result.exception), expected)
                self.capture._pipe.recv_bytes.assert_not_called()

    def test_protected_or_unverifiable_window_is_not_read(self):
        def protected(_hwnd, affinity):
            affinity._obj.value = 17  # WDA_EXCLUDEFROMCAPTURE
            return True

        dwm = Mock()
        dwm.DwmGetWindowAttribute.return_value = 0
        with patch.object(_wgc, "_dwm", dwm, create=True), patch.object(_wgc, "_open") as start:
            for check in (protected, lambda *_: False):
                self.user.GetWindowDisplayAffinity.side_effect = check
                pipe = Mock()
                pipe.recv_bytes.side_effect = [b"grab", b""]
                _wgc.serve(pipe, 123, (10, 20))
                pipe.send.assert_called_once_with(_wgc._DENIED)
            start.assert_not_called()

    def test_quiet_replies_require_a_successful_post_check(self):
        pipe, source = Mock(), Mock()
        pipe.recv_bytes.side_effect = [b"grab", b"grab", b""]
        source.grab.return_value = ((400, 300), None)
        checks = [None, None, None, ReadUnavailable(_wgc._GONE)]
        with patch.object(_wgc, "_check_capture", side_effect=checks), patch.object(
            _wgc, "_open", return_value=source
        ) as start:
            _wgc.serve(pipe, 123, (10, 20))
        start.assert_called_once()
        self.assertEqual(pipe.send.call_args_list, [call(None), call(_wgc._GONE)])
        pipe.send_bytes.assert_not_called()
        source.close.assert_called_once()
        with self.assertRaises(capture.FrameUnchanged):
            capture._rgb((400, 300), None)

    def test_worker_timeout_is_bounded_and_reaped(self):
        with patch.object(_wgc, "serve", _blocked_worker), patch.object(capture, "_START_TIMEOUT", 0.4):
            start = time.monotonic()
            with self.assertRaisesRegex(ReadUnavailable, "超时"):
                self.capture.grab()
            self.assertLess(time.monotonic() - start, 2.5)
            self.assertIsNone(self.capture._worker)


@unittest.skipUnless(sys.platform == "win32", "Win32 window handles")
class HandleTests(unittest.TestCase):
    def test_invalid_handle_values_are_rejected(self):
        for hwnd in (None, True, -1, 0, 1 << 100):
            with self.subTest(hwnd=hwnd), self.assertRaises(ReadUnavailable):
                capture.WindowCapture(hwnd)

    def test_desktop_handles_are_never_accepted(self):
        user = Mock()
        user.GetDesktopWindow.return_value = 123
        user.GetShellWindow.return_value = 456
        with patch.object(_wgc, "_user", user):
            for hwnd in (123, 456):
                with self.assertRaisesRegex(ReadUnavailable, "独立聊天"):
                    capture.WindowCapture(hwnd)
        user.GetWindowThreadProcessId.assert_not_called()
