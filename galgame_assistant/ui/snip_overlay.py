from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..capture import capture_rect


class SnipOverlay(QWidget):
    """Fullscreen translucent drag-to-capture overlay."""

    captured = Signal(str)
    cancelled = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.CrossCursor)

        virtual_geo = QRect()
        for screen in QGuiApplication.screens():
            virtual_geo = virtual_geo.united(screen.geometry())
        self.setGeometry(virtual_geo)

        self._origin: QPoint | None = None
        self._current: QPoint | None = None

    def _selection_rect(self) -> QRect:
        if self._origin is None or self._current is None:
            return QRect()
        return QRect(self._origin, self._current).normalized()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(12, 14, 24, 105))

        sel = self._selection_rect()
        if sel.width() > 2 and sel.height() > 2:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillRect(sel, Qt.GlobalColor.transparent)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

            pen = QPen(QColor("#ff7eb6"), 2)
            painter.setPen(pen)
            painter.drawRect(sel)

            painter.setPen(QColor("#ffffff"))
            painter.drawText(
                sel.left() + 6,
                max(18, sel.top() - 8),
                f"{sel.width()} × {sel.height()}  (松开截图 / Esc 取消)",
            )
        else:
            painter.setPen(QColor("#ffd6e8"))
            painter.drawText(
                28,
                38,
                "拖拽框选微信聊天记录区域（松开即刻分析，按 Esc 取消）",
            )

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.position().toPoint()
            self._current = self._origin
            self.update()
        elif event.button() == Qt.MouseButton.RightButton:
            self._cancel()

    def mouseMoveEvent(self, event) -> None:
        if self._origin is not None:
            self._current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._origin is None:
            return
        self._current = event.position().toPoint()
        sel = self._selection_rect()
        self._origin = None
        self._current = None

        if sel.width() < 24 or sel.height() < 24:
            self._cancel()
            return

        global_top_left = self.mapToGlobal(sel.topLeft())
        screen = QGuiApplication.screenAt(global_top_left) or QGuiApplication.primaryScreen()
        dpr = screen.devicePixelRatio() if screen else 1.0

        phys_left = int(round(global_top_left.x() * dpr))
        phys_top = int(round(global_top_left.y() * dpr))
        phys_w = int(round(sel.width() * dpr))
        phys_h = int(round(sel.height() * dpr))

        self.hide()
        QGuiApplication.processEvents()

        try:
            png_path = capture_rect(phys_left, phys_top, phys_w, phys_h)
            self.captured.emit(png_path)
        except Exception:
            self.cancelled.emit()
        self.close()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._cancel()

    def _cancel(self) -> None:
        self.hide()
        self.cancelled.emit()
        self.close()
