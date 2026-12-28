"""Window placement uses logical pixels; Win32 supplies physical coordinates."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QPoint, QRect, QSize

from galgame_assistant.models import AppSettings
from galgame_assistant.storage import Storage
from galgame_assistant.ui import placement
from galgame_assistant.win32_utils import WindowInfo


class PlacementTests(unittest.TestCase):
    def test_top_is_default_but_other_saved_choices_survive(self):
        self.assertEqual(AppSettings().dock_position, "top")
        with tempfile.TemporaryDirectory() as folder:
            db = Storage(Path(folder) / "test.db")
            settings = db.load_settings()
            self.assertEqual(settings.dock_position, "top")
            for position in ("bottom", "right", "top"):
                settings.dock_position = position
                db.save_settings(settings)
                self.assertEqual(db.load_settings().dock_position, position)

    def test_physical_window_is_matched_to_mixed_dpi_displays(self):
        primary = Mock()
        primary.geometry.return_value = QRect(0, 0, 1707, 1067)
        primary.devicePixelRatio.return_value = 1.5
        left = Mock()
        left.geometry.return_value = QRect(-1920, 408, 1920, 1080)
        left.devicePixelRatio.return_value = 1
        with patch.object(placement, "QGuiApplication") as gui:
            gui.screens.return_value = [left, primary]
            window = WindowInfo(11, "", "", 1800, 240, 2400, 1320)
            self.assertIs(placement.screen_for_window(window, left), primary)
            self.assertEqual(placement.logical_window(window, primary), QRect(1200, 160, 400, 720))
            across = WindowInfo(11, "", "", -125, 510, 800, 1000)
            self.assertIs(placement.screen_for_window(across, left), primary)
            secondary = WindowInfo(11, "", "", -1800, 420, -1100, 960)
            self.assertIs(placement.screen_for_window(secondary, primary), left)
            self.assertEqual(placement.logical_window(secondary, left), QRect(-1800, 420, 700, 540))

    def test_expansion_stays_at_top_even_when_chat_touches_bottom(self):
        for area in (QRect(0, 0, 1707, 1019), QRect(-1920, 408, 1920, 1032), QRect(0, 42, 800, 558)):
            for chat in (None, QRect(area.left(), area.bottom() - 300, 550, 300)):
                width = placement.panel_width(area, "top", chat)
                pt = QPoint(area.x() + (area.width() - width) // 2, area.y())
                for height in (80, 244, 395):
                    size = QSize(width, height)
                    self.assertEqual(placement.dock_point(area, size, "top", chat), pt)
                    self.assertTrue(area.contains(QRect(pt, size)))

    def test_bottom_and_right_remain_available(self):
        area = QRect(0, 24, 1600, 1000)
        chat = QRect(60, 180, 710, 440)
        size = QSize(560, 310)
        self.assertEqual(placement.dock_point(area, size, "bottom", chat), QPoint(135, 626))
        self.assertEqual(placement.dock_point(area, size, "right", chat), QPoint(778, 310))
        chat.moveLeft(875)
        self.assertEqual(placement.dock_point(area, size, "right", chat), QPoint(307, 310))
        self.assertEqual(placement.panel_width(area, "right", chat), 867)
