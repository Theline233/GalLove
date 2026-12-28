"""Geometry for the reply ribbon, in Qt logical pixels except for Win32 bounds."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize
from PySide6.QtGui import QGuiApplication, QScreen

from ..win32_utils import WindowInfo


def screen_for_window(window: WindowInfo, fallback: QScreen) -> QScreen:
    """Choose the screen with most of the window, not the screen at one corner."""
    native = QRect(window.left, window.top, window.width, window.height)
    best, largest = fallback, 0
    for screen in QGuiApplication.screens():
        bounds = screen.geometry()
        # Monitor origins keep their native coordinates on mixed-DPI Windows.
        overlap = native.intersected(QRect(bounds.topLeft(), bounds.size() * screen.devicePixelRatio()))
        area = overlap.width() * overlap.height()
        if area > largest:
            best, largest = screen, area
    return best


def logical_window(window: WindowInfo, screen: QScreen) -> QRect:
    origin = screen.geometry().topLeft()
    scale = screen.devicePixelRatio()
    return QRect(
        origin.x() + round((window.left - origin.x()) / scale),
        origin.y() + round((window.top - origin.y()) / scale),
        round(window.width / scale),
        round(window.height / scale),
    )


def panel_width(area: QRect, position: str, chat: QRect | None) -> int:
    width = min(1104, area.width() - 20)
    if position == "right" and chat is not None:
        side = max(chat.left() - area.left(), area.right() - chat.right()) - 8
        width = min(width, max(544, side))
    return width


def dock_point(area: QRect, size: QSize, position: str, chat: QRect | None) -> QPoint:
    """Top stays fixed when the panel grows. Other positions follow the chat."""
    x = area.left() + (area.width() - size.width()) // 2
    y = area.top()
    max_x = area.left() + area.width() - size.width()
    max_y = area.top() + area.height() - size.height()
    if chat is not None and position == "right":
        x = chat.right() + 1 + 8
        if x > max_x:
            x = chat.left() - size.width() - 8
        y = chat.top() + max(0, chat.height() - size.height())
    elif chat is not None and position == "bottom":
        x = chat.left() + (chat.width() - size.width()) // 2
        y = chat.bottom() + 1 + 6
    return QPoint(max(area.left(), min(x, max_x)), max(area.top(), min(y, max_y)))
