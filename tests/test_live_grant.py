"""Exercise grant matching without opening a system picker or capturing any windows."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from galgame_assistant.live import grant
from galgame_assistant.live.types import CaptureDenied, ReadUnavailable
from galgame_assistant.live.windows import ChatTarget
from galgame_assistant.win32_utils import WindowInfo


class GrantTests(TestCase):
    def setUp(self):
        self.target = ChatTarget(104, 19, "模拟会话", "ChatWnd", 987)
        self.info = WindowInfo(104, self.target.title, "ChatWnd", 30, 50, 630, 750)
        self.item = SimpleNamespace(display_name=self.target.title, size=SimpleNamespace(width=600, height=700))
        self.validate = self.enterContext(patch.object(grant, "validate_target", return_value=self.info))
        self.find = self.enterContext(patch.object(grant.win, "user32", create=True)).FindWindowExW
        self.find.side_effect = [104, None]
        dwm = self.enterContext(patch.object(grant._wgc, "_dwm", create=True))
        dwm.DwmGetWindowAttribute.return_value = 1

    def test_accepts_only_same_title_handle_and_size(self):
        grant.check_grant(self.item, self.target)
        self.assertEqual(self.find.call_count, 2)

    def test_no_monitors_or_other_windows(self):
        self.item.display_name = "屏幕 1"
        with self.assertRaises(CaptureDenied):
            grant.check_grant(self.item, self.target)
        self.find.assert_not_called()

    def test_rejects_duplicate_even_if_wechat_is_first(self):
        self.find.side_effect = [104, 105]
        with self.assertRaises(CaptureDenied):
            grant.check_grant(self.item, self.target)

    def test_rejects_wrong_size_and_changed_process(self):
        self.item.size.width += 200
        with self.assertRaises(CaptureDenied):
            grant.check_grant(self.item, self.target)
        self.validate.return_value = None
        with self.assertRaises(CaptureDenied):
            grant.check_grant(self.item, self.target)

    def test_while_resizing_wait_for_matching_bounds_without_reading_another_window(self):
        self.item.size.width += 20
        with self.assertRaises(ReadUnavailable) as mismatch:
            grant.check_grant(self.item, self.target, active=True)
        self.assertNotIsInstance(mismatch.exception, CaptureDenied)
        self.item.size.width -= 20
        self.find.side_effect = [104, None]
        grant.check_grant(self.item, self.target, active=True)
        self.find.side_effect = [104, 333]
        with self.assertRaises(CaptureDenied):
            grant.check_grant(self.item, self.target, active=True)
