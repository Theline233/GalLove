from __future__ import annotations

import os
import re
from contextlib import contextmanager
from dataclasses import replace

from PySide6.QtCore import QPoint, QRect, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from ..capture import capture_window
from ..live.session import Binding, LiveSession, LiveView
from ..live.types import CaptureDenied
from ..live.windows import is_background_only, paste_to_target, restore_behind, send_to_back, validate_target
from ..models import AnalysisResult, AppSettings, ReplyOption
from ..prompts import build_reply_prompt
from ..providers import create_provider
from ..providers.live import LiveProviderError, live_config_stamp
from ..storage import Storage
from ..win32_utils import (
    HOTKEY_ID_CAPTURE,
    HOTKEY_ID_CLIPBOARD,
    HOTKEY_ID_TOGGLE,
    activate_and_paste,
    find_wechat_window,
)
from .live_panel import BindChatDialog, LiveBar, pick_window_grant
from .placement import dock_point, logical_window, panel_width, screen_for_window
from .profile_dialog import ProfileDialog
from .settings_dialog import SettingsDialog
from .snip_overlay import SnipOverlay
from .styles import GALGAME_QSS


def _wrap_words(label: QLabel, text: str, width: int) -> None:
    """Allow long Latin words/URLs to wrap without altering the copied reply."""
    metrics = label.fontMetrics()

    def wrap(match: re.Match) -> str:
        token = match.group()
        return "\u200b".join(token) if metrics.horizontalAdvance(token) > width else token

    label.setText(re.sub(r"[!-~]{9,}", wrap, text))


def _make_tray_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#ff6ea8"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(4, 4, 56, 56, 16, 16)
    painter.setPen(QColor("#ffffff"))
    font = painter.font()
    font.setPointSize(24)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "G")
    painter.end()
    return QIcon(pixmap)


class AnalysisWorker(QThread):
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        settings: AppSettings,
        prompt: str,
        image_path: str | None = None,
        cleanup_image: bool = False,
    ) -> None:
        super().__init__()
        self._settings = AppSettings(**settings.__dict__)
        self._prompt = prompt
        self._image_path = image_path
        self._cleanup_image = cleanup_image

    def run(self) -> None:
        try:
            provider = create_provider(self._settings)
            result = provider.generate_replies(self._prompt, image_path=self._image_path)
            self.finished_ok.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            if self._cleanup_image and self._image_path:
                try:
                    os.remove(self._image_path)
                except OSError:
                    pass


class OptionCard(QFrame):
    """One whole card is a target. Keep the reply prominent and the reason below."""

    selected = Signal(object)

    def __init__(self, index: int, option: ReplyOption, parent=None) -> None:
        super().__init__(parent)
        self.option = option
        self.setObjectName("optionCard")
        self.setProperty("risk", option.risk)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(f"回复 {index}，{option.style}：{option.reply}")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

        layout = QVBoxLayout(self)
        layout.setSpacing(7)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.number = QLabel(f"{index:02d}")
        self.number.setObjectName("indexBadge")
        self.number.setProperty("branch", str(index))
        self.number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self.number)
        self.style_label = QLabel()
        self.style_label.setTextFormat(Qt.TextFormat.PlainText)
        self.style_label.setObjectName("styleLabel")
        self.style_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.style_label, 1)
        self.delta = f"{option.affection_delta:+d}"
        self.delta_label = QLabel()
        self.delta_label.setObjectName("deltaLabel")
        self.delta_label.setProperty("tone", "negative" if option.affection_delta < 0 else
                                    "positive" if option.affection_delta > 0 else "neutral")
        self.delta_label.setToolTip(f"预计好感度 {self.delta}")
        top.addWidget(self.delta_label)
        layout.addLayout(top)
        self.reply_label = self._text(option.reply, "replyLabel")
        layout.addWidget(self.reply_label, 1)
        self.reason_label = None
        if option.reason:
            self.reason_label = self._text(option.reason, "reasonLabel")
            layout.addWidget(self.reason_label)

    @staticmethod
    def _text(text: str, name: str) -> QLabel:
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setObjectName(name)
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        return label

    def fit_width(self, width: int) -> None:
        """Size to the actual column, not a label's preferred single-line width."""
        self.ensurePolished()
        compact = width < 216
        self.delta_label.setText(self.delta if compact else f"好感 {self.delta}")
        pad = 9 if compact else 12
        self.layout().setContentsMargins(pad, 10, pad, 10)
        inner = width - 2 * pad - 2
        title = f"{self.option.emoji} {self.option.style}".strip()
        space = inner - self.delta_label.sizeHint().width() - self.number.sizeHint().width() - 12
        self.style_label.setText(self.style_label.fontMetrics().elidedText(
            title, Qt.TextElideMode.ElideRight, max(32, space)))
        self.style_label.setToolTip(title if self.style_label.text() != title else "")
        for label, text in ((self.reply_label, self.option.reply), (self.reason_label, self.option.reason)):
            if label is not None:
                label.setMinimumHeight(0)
                _wrap_words(label, text, inner)
                label.setMinimumHeight(max(label.fontMetrics().height(), label.heightForWidth(inner)))

    def mark_chosen(self, selected: bool) -> None:
        self.setProperty("chosen", selected)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.selected.emit(self.option)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self.selected.emit(self.option)
            event.accept()
            return
        super().keyPressEvent(event)


class GalgameOverlayWindow(QWidget):
    """Translucent always-on-top Galgame option panel docked near WeChat."""

    def __init__(self, storage: Storage, settings: AppSettings) -> None:
        super().__init__()
        self.storage = storage
        self.settings = settings
        self.setStyleSheet(GALGAME_QSS)
        self.setWindowTitle("GalLove · 回复助手")

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        screen = QGuiApplication.screenAt(QCursor.pos()) or self.screen()
        self._work_area = screen.availableGeometry()
        self._chat_rect: QRect | None = None
        self.setFixedWidth(panel_width(self._work_area, settings.dock_position, None))
        self._columns = 0
        self._wide_header: bool | None = None

        self._drag_offset: QPoint | None = None
        self._user_moved = False
        self._in_dialog = False
        self._docked_wechat = False
        self._worker: AnalysisWorker | None = None
        self._manual_pending = False
        self._manual_copy_only = False
        self._binding_revision = 0
        self._manual_revision = 0
        self._snip_revision = 0
        self._snip_overlay: SnipOverlay | None = None
        self._last_result: AnalysisResult | None = None
        self._last_saved_msg_id: int | None = None
        self._last_chosen_option: ReplyOption | None = None
        self._feedback_context = ""
        self._loading_dots = 0
        self._binding: Binding | None = None
        self._watcher: LiveSession | None = None
        self._seen_view: LiveView | None = None
        self._last_announced: AnalysisResult | None = None
        self._retiring: list[LiveSession] = []
        self._quitting = False

        self._build_ui()
        self._setup_tray()
        self._setup_timers()
        self._update_status_pill()
        self._show_welcome_state()
        self.move(dock_point(self._work_area, self.size(), "top", None))

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)

        self.container = QFrame()
        self.container.setObjectName("overlayContainer")
        outer.addWidget(self.container)

        root = QVBoxLayout(self.container)
        root.setContentsMargins(0, 0, 0, 9)
        root.setSpacing(7)

        # Header Bar (draggable)
        self.header = QFrame()
        self.header.setObjectName("headerBar")
        self.header_layout = QGridLayout(self.header)
        self.header_layout.setContentsMargins(14, 8, 10, 8)
        self.header_layout.setHorizontalSpacing(10)
        self.header_layout.setVerticalSpacing(8)
        self.header_layout.setColumnStretch(1, 1)
        identity = QHBoxLayout()
        identity.setSpacing(8)
        brand = QLabel("GalLove")
        brand.setObjectName("brandLabel")
        identity.addWidget(brand)
        self.status_pill = QLabel()
        self.status_pill.setObjectName("statusPill")
        identity.addWidget(self.status_pill)
        self.header_layout.addLayout(identity, 0, 0)
        tools = QHBoxLayout()
        tools.setSpacing(5)
        self.header_layout.addLayout(tools, 0, 2)

        self.btn_capture = QPushButton("截屏")
        self.btn_capture.setObjectName("iconBtn")
        self.btn_capture.setToolTip("截取聊天区域并生成选项 (Alt+G)")
        self.btn_capture.clicked.connect(self.trigger_capture)

        self.btn_clip = QPushButton("剪贴板")
        self.btn_clip.setObjectName("iconBtn")
        self.btn_clip.setToolTip("读取剪贴板里的对话并分析 (Alt+C)")
        self.btn_clip.clicked.connect(self.trigger_clipboard)

        self.btn_input = QPushButton("输入")
        self.btn_input.setObjectName("iconBtn")
        self.btn_input.setToolTip("展开/收起手动输入与意图栏")
        self.btn_input.clicked.connect(self._toggle_input_bar)

        self.btn_profile = QPushButton("画像")
        self.btn_profile.setObjectName("iconBtn")
        self.btn_profile.setToolTip("管理女友性格画像、导入历史聊天、查看长期记忆")
        self.btn_profile.clicked.connect(self.open_profile_dialog)

        self.btn_settings = QPushButton("设置")
        self.btn_settings.setObjectName("iconBtn")
        self.btn_settings.setToolTip("设置（切换 Codex / Claude / Agy / API）")
        self.btn_settings.clicked.connect(self.open_settings_dialog)

        self.btn_hide = QPushButton("—")
        self.btn_hide.setObjectName("iconBtn")
        self.btn_hide.setToolTip("隐藏到系统托盘 (Alt+H)")
        self.btn_hide.clicked.connect(self.hide)

        self.btn_quit = QPushButton("×")
        self.btn_quit.setObjectName("iconBtn")
        self.btn_quit.setToolTip("退出 GalLove")
        self.btn_quit.clicked.connect(self.quit_app)

        for btn in (
            self.btn_capture,
            self.btn_clip,
            self.btn_input,
            self.btn_profile,
            self.btn_settings,
            self.btn_hide,
            self.btn_quit,
        ):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if btn in (self.btn_profile, self.btn_hide):
                tools.addSpacing(5)
            tools.addWidget(btn)

        root.addWidget(self.header)

        # Inner content padding wrapper
        body = QVBoxLayout()
        body.setContentsMargins(12, 0, 12, 0)
        body.setSpacing(7)
        root.addLayout(body)

        self.live_bar = LiveBar(self)
        self.live_bar.choose.clicked.connect(self.open_bind_dialog)
        self.live_bar.back.clicked.connect(self._send_to_back)
        self.live_bar.grant.clicked.connect(self._request_grant)
        self.live_bar.retry.clicked.connect(self._retry_live)
        self.live_bar.pause.clicked.connect(self.toggle_watching)
        self.live_bar.stop.clicked.connect(self.stop_watching)
        self.header_layout.addWidget(self.live_bar, 0, 1)

        # Collapsible quick-input bar
        self.input_bar = QFrame()
        self.input_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.input_bar)
        self.input_layout.setContentsMargins(0, 0, 0, 0)
        self.input_layout.setSpacing(7)
        self.her_text_edit = QLineEdit()
        self.her_text_edit.setPlaceholderText("对方说的话")
        self.her_text_edit.returnPressed.connect(self.trigger_manual_analyze)
        self.input_layout.addWidget(self.her_text_edit, 1)
        self.intent_edit = QLineEdit()
        self.intent_edit.setPlaceholderText("你想表达什么？（选填）")
        self.intent_edit.returnPressed.connect(self.trigger_manual_analyze)
        self.input_layout.addWidget(self.intent_edit, 1)
        self.btn_go = QPushButton("生成选项")
        self.btn_go.setObjectName("accentBtn")
        self.btn_go.clicked.connect(self.trigger_manual_analyze)
        self.input_layout.addWidget(self.btn_go)
        self.input_bar.setVisible(False)
        body.addWidget(self.input_bar)

        # Mood / Subtext Banner
        self.mood_banner = QFrame()
        self.mood_banner.setObjectName("moodBanner")
        self.summary_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.mood_banner)
        self.summary_layout.setContentsMargins(10, 6, 10, 6)
        self.summary_layout.setSpacing(12)
        mood_group = QWidget()
        mood_group.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        mood = QHBoxLayout(mood_group)
        mood.setContentsMargins(0, 0, 0, 0)
        mood.setSpacing(7)
        self.mood_badge = QLabel()
        self.mood_badge.setTextFormat(Qt.TextFormat.PlainText)
        self.mood_badge.setObjectName("moodBadge")
        mood.addWidget(self.mood_badge)
        danger = QLabel("危险度")
        danger.setObjectName("dangerLabel")
        mood.addWidget(danger)
        self.danger_bar = QProgressBar()
        self.danger_bar.setObjectName("dangerBar")
        self.danger_bar.setRange(0, 100)
        self.danger_bar.setTextVisible(False)
        self.danger_bar.setFixedSize(72, 6)
        mood.addWidget(self.danger_bar)
        self.danger_value = QLabel()
        mood.addWidget(self.danger_value)
        self.summary_layout.addWidget(
            mood_group, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.detected_label = QLabel()
        self.detected_label.setTextFormat(Qt.TextFormat.PlainText)
        self.detected_label.setObjectName("detectedLabel")
        self.detected_label.setWordWrap(True)
        self.summary_layout.addWidget(self.detected_label)
        self.subtext_label = QLabel()
        self.subtext_label.setTextFormat(Qt.TextFormat.PlainText)
        self.subtext_label.setObjectName("subtextLabel")
        self.subtext_label.setWordWrap(True)
        self.summary_layout.addWidget(self.subtext_label, 1)
        body.addWidget(self.mood_banner)

        # Options container
        self.options_area = QScrollArea()
        self.options_area.setFrameShape(QFrame.Shape.NoFrame)
        self.options_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.options_area.setWidgetResizable(True)
        self.options_area.setObjectName("optionsArea")
        options = QWidget()
        options.setObjectName("optionsBody")
        self.options_layout = QGridLayout(options)
        self.options_layout.setContentsMargins(0, 0, 0, 0)
        self.options_layout.setSpacing(9)
        self.options_area.setWidget(options)
        body.addWidget(self.options_area)

        # Footer status + feedback buttons
        footer = QHBoxLayout()
        footer.setContentsMargins(2, 0, 2, 0)
        footer.setSpacing(8)
        self.footer_status = QLabel("点击选项自动复制并粘贴到聊天框（绝不自动回车发送）")
        self.footer_status.setObjectName("footerStatus")
        self.footer_status.setWordWrap(True)
        self.footer_status.setTextFormat(Qt.TextFormat.PlainText)
        footer.addWidget(self.footer_status, stretch=1)

        self.btn_fb_good = QPushButton("👍 哄好了")
        self.btn_fb_good.setObjectName("fbBtn")
        self.btn_fb_good.setVisible(False)
        self.btn_fb_good.clicked.connect(lambda: self._submit_feedback("good"))

        self.btn_fb_bad = QPushButton("👎 翻车了")
        self.btn_fb_bad.setObjectName("fbBtn")
        self.btn_fb_bad.setVisible(False)
        self.btn_fb_bad.clicked.connect(lambda: self._submit_feedback("bad"))

        footer.addWidget(self.btn_fb_good)
        footer.addWidget(self.btn_fb_bad)
        self.fold_btn = QPushButton("收起回复")
        self.fold_btn.setObjectName("foldBtn")
        self.fold_btn.setToolTip("收起或展开本轮回复，继续跟随新消息")
        self.fold_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fold_btn.clicked.connect(self._toggle_replies)
        self.fold_btn.hide()
        footer.addWidget(self.fold_btn)
        body.addLayout(footer)

    def _setup_tray(self) -> None:
        self.tray = QSystemTrayIcon(_make_tray_icon(), self)
        self.tray.setToolTip("GalLove · Galgame 恋爱回复助手")
        menu = QMenu(self)
        self.tray_menu = menu
        menu.addAction("显示 / 隐藏 (Alt+H)", self.toggle_visibility)
        self.tray_watch = menu.addAction("选择独立聊天", self._tray_watch)
        self.tray_restore = menu.addAction("还原并置后独立聊天", self._restore_behind)
        self.tray_restore.setVisible(False)
        self.tray_stop = menu.addAction("结束跟随", self.stop_watching)
        self.tray_stop.setEnabled(False)
        menu.addSeparator()
        menu.addAction("📷 截屏分析 (Alt+G)", self.trigger_capture)
        menu.addAction("📋 剪贴板分析 (Alt+C)", self.trigger_clipboard)
        menu.addSeparator()
        menu.addAction("💝 女友画像 & 记忆库", self.open_profile_dialog)
        menu.addAction("⚙️ 设置", self.open_settings_dialog)
        menu.addSeparator()
        menu.addAction("退出", self.quit_app)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.messageClicked.connect(self._reveal)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def _setup_timers(self) -> None:
        self._dock_timer = QTimer(self)
        self._dock_timer.setInterval(300)
        self._dock_timer.timeout.connect(self._poll_windows)
        self._dock_timer.start()

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(380)
        self._anim_timer.timeout.connect(self._tick_loading_anim)

        self._live_timer = QTimer(self)
        self._live_timer.setInterval(110)
        self._live_timer.timeout.connect(self._sync_live)
        # Qt posts the smaller layout minimum after hiding the old reply list.
        self._refit = QTimer(self)
        self._refit.setSingleShot(True)
        self._refit.timeout.connect(self._settle_geometry)

    # ------------------------------------------------------------------
    # State & Helpers
    # ------------------------------------------------------------------
    def _provider_label(self) -> str:
        return {
            "codex": "Codex",
            "claude": "Claude",
            "agy": "Agy",
            "openai_api": "API",
            "mock": "演示",
        }.get(self.settings.provider, self.settings.provider)

    def _update_status_pill(self) -> None:
        live_demo = self._binding and self._binding.demo and self._seen_view is not None
        self.status_pill.setText("本机试读" if live_demo else self._provider_label())
        self.status_pill.setToolTip(
            "屏幕顶部居中" if self.settings.dock_position == "top" and self.settings.dock_to_wechat
            else "跟随微信" if self._docked_wechat else "自由悬浮"
        )

    def _clear_options(self) -> None:
        self.options_area.hide()
        self.fold_btn.hide()
        self._columns = 0
        while self.options_layout.count():
            item = self.options_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()

    def _clear_analysis(self, keep_feedback: bool = False) -> None:
        self._clear_options()
        self._last_result = None
        self.mood_banner.hide()
        self.detected_label.clear()
        self.subtext_label.clear()
        self._set_danger_display(0)
        if not keep_feedback:
            self._last_saved_msg_id = None
            self._last_chosen_option = None
            self._feedback_context = ""
            self.btn_fb_good.hide()
            self.btn_fb_bad.hide()

    def _show_welcome_state(self) -> None:
        self._clear_analysis()
        self.footer_status.setText("Alt+G  截屏     ·     Alt+C  剪贴板     ·     Alt+H  显示或隐藏")
        self._fit_panel()

    def _toggle_replies(self) -> None:
        if self._last_result is None:
            return
        expand = self.options_area.isHidden()
        if expand:
            self._reset_top_anchor()
        self.options_area.setVisible(expand)
        self.mood_banner.setVisible(expand)
        self.fold_btn.setText("收起回复" if expand else "展开回复")
        self._fit_panel()

    def _fit_options(self, content_width: int) -> None:
        grid = self.options_layout
        cards = [grid.itemAt(i).widget() for i in range(grid.count())]
        if not cards:
            return
        columns = min(len(cards), 4 if content_width >= 740 else 2)
        if self._columns != columns:
            for card in cards:
                grid.removeWidget(card)
            for i, card in enumerate(cards):
                grid.addWidget(card, i // columns, i % columns)
            for i in range(4):
                grid.setColumnStretch(i, 1 if i < columns else 0)
            self._columns = columns

        def measure(width: int) -> int:
            column_width = (width - (columns - 1) * grid.spacing()) // columns
            height = 0
            for first in range(0, len(cards), columns):
                row = cards[first:first + columns]
                for card in row:
                    card.fit_width(column_width)
                # Align explanations across columns, even when one wraps.
                reasons = [c.reason_label for c in row if c.reason_label is not None]
                reason_height = max((label.minimumHeight() for label in reasons), default=0)
                for label in reasons:
                    label.setMinimumHeight(reason_height)
                row_height = max(card.layout().minimumSize().height() for card in row) + 2
                for card in row:
                    card.setFixedHeight(row_height)
                height += row_height + (grid.spacing() if first else 0)
            return height

        reserve = 195 if self._wide_header else 266
        if not self.input_bar.isHidden():
            reserve += 48 if self.width() >= 680 else 118
        limit = max(125, self._work_area.height() - reserve)
        height = measure(content_width)
        if height > limit:
            height = measure(content_width - self.options_area.verticalScrollBar().sizeHint().width())
        self.options_area.widget().setMinimumHeight(height)
        self.options_area.setFixedHeight(min(height, limit))

    def _fit_panel(self) -> None:
        wide = self.width() >= 940
        if self._wide_header != wide:
            self._wide_header = wide
            self.header_layout.removeWidget(self.live_bar)
            if wide:
                self.header_layout.addWidget(self.live_bar, 0, 1)
            else:
                self.header_layout.addWidget(self.live_bar, 1, 0, 1, 3)
            self.live_bar.layout().setContentsMargins(12 if wide else 0, 0, 12 if wide else 0, 0)
        narrow = self.width() < 680
        direction = QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight
        self.input_layout.setDirection(direction)
        self.summary_layout.setDirection(direction)
        self.summary_layout.setSpacing(5 if narrow else 14)
        self.detected_label.ensurePolished()
        detected = self.detected_label.text().replace("\u200b", "")
        max_text = self.width() - 64 if narrow else self.width() // 3
        measured = self.detected_label.fontMetrics().horizontalAdvance(detected) + 3
        self.detected_label.setFixedWidth(min(measured, max_text))
        _wrap_words(self.detected_label, detected, max_text)
        _wrap_words(self.subtext_label, self.subtext_label.text().replace("\u200b", ""),
                    self.width() - 64 if narrow else self.width() // 4)
        self.detected_label.setVisible(bool(self.detected_label.text()))
        self.subtext_label.setVisible(bool(self.subtext_label.text()))
        if not self.options_area.isHidden():
            self._fit_options(self.width() - 38)
        self._settle_geometry()
        self._refit.start(0)

    def _settle_geometry(self) -> None:
        self.layout().activate()
        height = self.layout().totalHeightForWidth(self.width())
        self.resize(self.width(), height if height > 0 else self.sizeHint().height())
        if self._user_moved or self._drag_offset is not None or not self.settings.dock_to_wechat:
            return
        position = dock_point(self._work_area, self.size(), self.settings.dock_position, self._chat_rect)
        if position != self.pos():
            self.move(position)

    def _set_danger_display(self, level: int) -> None:
        val = max(0, min(100, int(level)))
        self.danger_bar.setValue(val)
        if val >= 70:
            color = "#ff6b6b"
        elif val >= 40:
            color = "#ffb84d"
        else:
            color = "#4be39b"
        self.danger_bar.setStyleSheet(
            f"QProgressBar#dangerBar::chunk {{ border-radius: 4px; background-color: {color}; }}"
        )
        self.danger_value.setText(f"{val}%")
        self.danger_value.setStyleSheet(f"color: {color}; font-size: 11px; font-weight: 700;")

    def _toggle_input_bar(self) -> None:
        self.input_bar.setVisible(not self.input_bar.isVisible())
        if self.input_bar.isVisible():
            self.btn_go.setText("暂停并手动分析" if self._watcher else "生成选项")
            self.her_text_edit.setFocus()
        self._fit_panel()

    # ------------------------------------------------------------------
    # One explicitly selected, session-only chat
    # ------------------------------------------------------------------
    def open_bind_dialog(self) -> None:
        if self._in_dialog or self._binding or self._manual_busy():
            return
        profile = self.storage.get_profile(self.settings.active_profile_id)
        dialog = BindChatDialog(self.settings, profile.name, self)
        accepted = self._exec_dialog(dialog)
        dialog.deleteLater()
        if accepted and dialog.binding is not None:
            self._begin_watching(dialog.binding)

    def _begin_watching(self, binding: Binding, *, grant=None) -> None:
        if self._manual_busy() or self._watcher is not None:
            return
        if validate_target(binding.target) is None:
            self._end_binding("目标窗口已变化，请重新选择")
            return
        try:
            route = () if binding.demo else live_config_stamp(self.settings)
        except LiveProviderError as exc:
            self._end_binding(str(exc))
            return
        if binding.route is not None and binding.route != route:
            self._end_binding("Codex 接入配置已更改，请重新确认后选择聊天")
            return
        binding = replace(binding, route=route)
        self._binding_revision += 1
        self._binding = binding
        self._user_moved = False
        self.input_bar.hide()
        self._clear_analysis()
        if binding.use_picker and grant is None:
            self._seen_view = LiveView("permission", "请在 Windows 选窗中确认这个独立聊天")
            self._update_watch_controls(self._seen_view)
            self.footer_status.setText("只选上方聊天窗口，请勿选择整个屏幕。")
            self._fit_panel()
            self._request_grant()
            return
        self._watcher = LiveSession(binding, self.settings, self.storage, grant=grant)
        self._seen_view = None
        self._sync_live()
        self._live_timer.start()
        self._watcher.start()

    def _detach_watcher(self) -> None:
        self._live_timer.stop()
        if self._watcher is not None:
            self._watcher.stop()
            self._retiring.append(self._watcher)
        self._watcher = None
        self._seen_view = None
        self._last_announced = None
        self.btn_go.setText("生成选项")
        self._clear_analysis()

    def _update_watch_controls(self, view: LiveView | None = None) -> None:
        self.live_bar.update_state(self._binding, view)
        restore = bool(self._binding and view and view.phase == "blocked"
                       and is_background_only(self._binding.target.hwnd))
        self.live_bar.back.setProperty("restore", restore)
        self.live_bar.back.setText("还原并置后" if restore else "置后")
        self.live_bar.back.setToolTip(
            "还原被最小化的独立聊天，放在其他窗口后面" if restore else "将独立聊天放到其他窗口后面，不最小化"
        )
        self._update_status_pill()
        if hasattr(self, "tray_watch"):
            self.tray_restore.setVisible(restore)
            permission = view and view.phase == "permission"
            action = "暂停跟随" if self._watcher else ("继续跟随" if self._binding else "选择独立聊天")
            if permission:
                action = "授权窗口"
            self.tray_watch.setText(action)
            self.tray_stop.setEnabled(self._binding is not None)
            tip = "实时回复中" if self._watcher else ("已暂停" if self._binding else "回复助手")
            self.tray.setToolTip("GalLove · 等待授权" if permission else f"GalLove · {tip}")

    def toggle_watching(self) -> None:
        if self._watcher:
            self._detach_watcher()
            self._update_watch_controls()
            self.footer_status.setText("读取已暂停。你仍可以使用截屏、剪贴板和手动输入。")
            self._fit_panel()
        elif self._binding:
            self._begin_watching(self._binding)

    def _end_binding(self, reason: str = "") -> None:
        self._binding_revision += 1
        self._detach_watcher()
        self._binding = None
        self._update_watch_controls(LiveView("lost", reason) if reason else None)
        self._show_welcome_state()

    def stop_watching(self) -> None:
        self._end_binding()

    def _send_to_back(self) -> None:
        if not self._binding:
            return
        if self.live_bar.back.property("restore"):
            self._restore_behind()
            return
        if send_to_back(self._binding.target):
            self.footer_status.setText("已把聊天放到其他窗口后面。Alt+H 可隐藏助手，跟随继续。")
        else:
            self.footer_status.setText("置后失败，请先还原独立聊天窗口。")
        self._fit_panel()

    def _restore_behind(self) -> None:
        if not self._binding or not self._watcher or not self.live_bar.back.property("restore"):
            return
        if restore_behind(self._binding.target):
            self.footer_status.setText("已请求还原独立聊天，正在等待读取恢复")
        else:
            self.footer_status.setText("请从任务栏手动还原独立聊天窗口，不是微信主窗口")
            self._notify_hidden("请从任务栏手动还原独立聊天窗口。")
        self._fit_panel()

    def _retry_live(self) -> None:
        if self._watcher:
            self._watcher.retry()

    def _request_grant(self) -> None:
        binding = self._binding
        if (self._in_dialog or self._manual_busy() or not binding
                or not self._seen_view or self._seen_view.phase != "permission"
                or not self.live_bar.grant.isEnabled()):
            return
        self.live_bar.grant.setEnabled(False)
        try:
            with self._dialog_layer(native_picker=True):
                item = pick_window_grant(self, binding)
        except CaptureDenied as exc:
            self.footer_status.setText(str(exc))
            return
        finally:
            self.live_bar.grant.setEnabled(True)
        if self._quitting or binding is not self._binding:
            return
        if item is None:
            self.footer_status.setText("未授权，当前没有读取任何窗口")
            return
        self._detach_watcher()
        self._begin_watching(replace(binding, use_picker=True), grant=item)

    def _sync_live(self) -> None:
        if self._watcher is None:
            return
        view = self._watcher.view
        if view == self._seen_view and view.result is self._seen_view.result:
            return
        if view.phase == "lost":
            self._end_binding(view.detail)
            self._notify_hidden("实时跟随已结束，请打开助手查看。")
            return
        previous = self._seen_view
        self._seen_view = view
        self._update_watch_controls(view)
        if view.result is not None:
            self.render_analysis_result(view.result)
            if self._last_announced is not view.result:
                self._notify_hidden("4 条回复已就绪，点击查看。")
                self._last_announced = view.result
        else:
            self._clear_analysis(keep_feedback=view.phase == "watching")
            if view.phase == "permission":
                self._binding = replace(self._binding, use_picker=True)
                self._live_timer.stop()
                self.footer_status.setText("已停止读取。授权时只选上方聊天窗口，不要选整个屏幕。")
                self._notify_hidden("需要你在 Windows 中选择聊天窗口，已停止读取。")
            elif view.phase == "blocked":
                self.footer_status.setText("等待读取恢复，暂不调用模型。")
                if previous is None or previous.phase != "blocked":
                    self._notify_hidden("暂时读不到聊天，请查看独立窗口状态。")
            elif view.phase == "error":
                self.footer_status.setText("只在点击重试或收到新消息时再次调用模型。")
                self._notify_hidden("生成失败，请打开助手查看。")
            else:
                self.footer_status.setText("Alt+H 隐藏后继续跟随   ·   只生成建议，不自动发送")
        self._fit_panel()

    def _notify_hidden(self, text: str) -> None:
        if not self._in_dialog and not self.isVisible() and getattr(self, "tray", None) and self.tray.isVisible():
            # A notification can appear on the lock screen. Do not include chat data.
            self.tray.showMessage("GalLove", text, QSystemTrayIcon.MessageIcon.Information, 2800)

    def _reveal(self) -> None:
        if self._in_dialog:
            return
        self.show()
        self.raise_()

    def _tray_watch(self) -> None:
        if self._in_dialog:
            return
        if self._seen_view and self._seen_view.phase == "permission":
            self._reveal()
            self._request_grant()
        elif self._binding:
            if not self._watcher and self._binding.use_picker:
                self._reveal()
            self.toggle_watching()
        else:
            self._reveal()
            self.open_bind_dialog()

    # ------------------------------------------------------------------
    # Window Dragging & WeChat Auto-Docking
    # ------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= self.header.height() + 10:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self._user_moved = True
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
        super().mouseReleaseEvent(event)

    def _reset_top_anchor(self) -> None:
        # A drag is temporary in top mode; free positioning is never overridden.
        if self.settings.dock_to_wechat and self.settings.dock_position == "top" and self._drag_offset is None:
            self._user_moved = False

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._reset_top_anchor()
        self._poll_windows()

    def _poll_windows(self) -> None:
        self._retiring = [t for t in self._retiring if t.is_alive()]
        target = self._binding.target if self._binding else None
        bound_info = validate_target(target) if target else None
        if target and bound_info is None:
            self._end_binding("独立窗口已关闭或身份变化，请重新选择")
            self._notify_hidden("目标窗口已变化，跟随已结束。")
            return
        if not self.isVisible() or self._drag_offset is not None:
            return

        follow = self.settings.dock_to_wechat and not self._user_moved
        wechat = None
        if follow:
            if target:
                if not is_background_only(target.hwnd):
                    wechat = bound_info
            else:
                wechat = find_wechat_window()
        if self._docked_wechat != bool(wechat):
            self._docked_wechat = bool(wechat)
            self._update_status_pill()

        screen = screen_for_window(wechat, self.screen()) if wechat else self.screen()
        area = screen.availableGeometry()
        self._chat_rect = logical_window(wechat, screen) if wechat else None
        align = self.settings.dock_position
        width = (min(self.width(), area.width() - 20) if self._user_moved
                 else panel_width(area, align, self._chat_rect))
        if area != self._work_area or width != self.width():
            self._work_area = area
            self.setFixedWidth(width)
            self._fit_panel()
        elif follow:
            pos = dock_point(area, self.size(), align, self._chat_rect)
            if pos != self.pos():
                self.move(pos)

    # ------------------------------------------------------------------
    # Triggers & Hotkeys
    # ------------------------------------------------------------------
    def handle_hotkey(self, hotkey_id: int) -> None:
        if hotkey_id == HOTKEY_ID_CAPTURE:
            self.trigger_capture()
        elif hotkey_id == HOTKEY_ID_CLIPBOARD:
            self.trigger_clipboard()
        elif hotkey_id == HOTKEY_ID_TOGGLE:
            self.toggle_visibility()

    def toggle_visibility(self) -> None:
        if self._in_dialog:
            return
        if self.isVisible():
            self.hide()
        else:
            self._user_moved = False
            self._reveal()

    def _manual_busy(self) -> bool:
        return self._manual_pending or (self._worker is not None and self._worker.isRunning())

    def trigger_capture(self) -> None:
        if self._in_dialog or self._manual_busy():
            return
        if self._watcher:
            self.toggle_watching()

        if self.settings.capture_mode == "window" and not self._binding:
            wechat = find_wechat_window()
            if wechat is not None:
                try:
                    self.hide()
                    QGuiApplication.processEvents()
                    png_path = capture_window(wechat)
                    self.show()
                    self.raise_()
                    self._start_analysis(current_text="", image_path=png_path, cleanup_image=True)
                    return
                except Exception as exc:
                    self.show()
                    self.footer_status.setText(f"窗口截图失败：{exc}")
                    return

        self.hide()
        QGuiApplication.processEvents()
        self._snip_revision = self._binding_revision
        self._snip_overlay = SnipOverlay()
        self._snip_overlay.captured.connect(self._on_region_captured)
        self._snip_overlay.cancelled.connect(self._on_region_cancelled)
        self._snip_overlay.show()

    def _on_region_captured(self, png_path: str) -> None:
        self.show()
        self.raise_()
        if self._snip_revision != self._binding_revision:
            try:
                os.remove(png_path)
            except OSError:
                pass
            self.footer_status.setText("绑定已变化，未提交本次截图")
            return
        text = self.her_text_edit.text().strip() if self.input_bar.isVisible() else ""
        self._start_analysis(current_text=text, image_path=png_path, cleanup_image=True)

    def _on_region_cancelled(self) -> None:
        self.show()
        self.raise_()
        self.footer_status.setText("已取消截屏")

    def trigger_clipboard(self) -> None:
        if self._in_dialog or self._manual_busy():
            return
        clip_text = QApplication.clipboard().text().strip()
        if not clip_text:
            self.show()
            self.footer_status.setText("剪贴板是空的，请先复制她发的消息或使用截屏 (Alt+G)")
            return
        self.her_text_edit.setText(clip_text)
        self.show()
        self.raise_()
        self._start_analysis(current_text=clip_text, image_path=None, cleanup_image=False)

    def trigger_manual_analyze(self) -> None:
        text = self.her_text_edit.text().strip()
        intent = self.intent_edit.text().strip()
        if not text and not intent:
            self.footer_status.setText("请输入她说的话，或直接点“截屏”")
            return
        self._start_analysis(current_text=text, image_path=None, cleanup_image=False)

    # ------------------------------------------------------------------
    # Analysis Pipeline
    # ------------------------------------------------------------------
    def _start_analysis(
        self,
        current_text: str,
        image_path: str | None = None,
        cleanup_image: bool = False,
    ) -> None:
        if self._manual_busy():
            if cleanup_image and image_path:
                try:
                    os.remove(image_path)
                except OSError:
                    pass
            return
        if self._watcher:
            self.toggle_watching()
        self._manual_revision = self._binding_revision
        self._manual_copy_only = self._binding is not None or not self.settings.auto_paste
        self._clear_analysis()
        self.mood_banner.show()

        profile = self.storage.get_profile(self.settings.active_profile_id)
        memories = self.storage.get_relevant_memories(profile.id, current_text, limit=12)
        recent = self.storage.get_recent_messages(profile.id, limit=10)
        prompt = build_reply_prompt(
            profile=profile,
            memories=memories,
            recent_messages=recent,
            current_text=current_text,
            user_intent=self.intent_edit.text().strip(),
            has_image=bool(image_path),
        )

        self._set_manual_busy(True)
        self.mood_badge.setText("分析中")
        self.detected_label.setText(f"正在调用 {self._provider_label()} 读取语境…" if not image_path else f"正在用 {self._provider_label()} 识别截图与表情包…")
        self.subtext_label.setText("正在读取她的心思.")
        self._loading_dots = 1
        self._anim_timer.start()
        self._fit_panel()

        self._worker = AnalysisWorker(
            settings=self.settings,
            prompt=prompt,
            image_path=image_path,
            cleanup_image=cleanup_image,
        )
        self._worker.finished_ok.connect(self._on_analysis_ok)
        self._worker.failed.connect(self._on_analysis_failed)
        self._worker.start()

    def _set_manual_busy(self, busy: bool) -> None:
        self._manual_pending = busy
        for button in (self.btn_capture, self.btn_clip, self.btn_go, self.live_bar.pause,
                       self.live_bar.choose, self.live_bar.stop, self.live_bar.grant):
            button.setEnabled(not busy)
        if hasattr(self, "tray_watch"):
            self.tray_watch.setEnabled(not busy)
            self.tray_stop.setEnabled(not busy and self._binding is not None)

    def _tick_loading_anim(self) -> None:
        self._loading_dots = (self._loading_dots % 3) + 1
        self.subtext_label.setText("正在读取她的心思" + "." * self._loading_dots)

    def _finish_manual(self) -> bool:
        self._anim_timer.stop()
        self._set_manual_busy(False)
        if self._quitting or self._manual_revision != self._binding_revision:
            return False
        if self._binding and validate_target(self._binding.target) is None:
            self._end_binding("窗口已变化，已丢弃本次分析结果")
            return False
        return True

    def _on_analysis_ok(self, result: AnalysisResult) -> None:
        if not self._finish_manual():
            return

        self.render_analysis_result(result)

        if result.detected_her_message:
            self.storage.add_message(
                profile_id=self.settings.active_profile_id,
                role="her",
                content=result.detected_her_message,
                mood=result.mood,
            )

    def render_analysis_result(self, result: AnalysisResult) -> None:
        """Render an AnalysisResult into the Galgame mood banner and option cards."""
        if result is not self._last_result:
            self._reset_top_anchor()
        self._last_result = result
        self.mood_banner.show()
        self.mood_badge.setText(result.mood[:22])
        self._set_danger_display(result.danger_level)
        detected = "  /  ".join(result.detected_her_message.splitlines())
        if len(detected) > 76:
            detected = "…" + detected[-75:]
        self.detected_label.setText(f"对方：{detected}" if detected else "")
        self.subtext_label.setText(f"可能的意思：{result.subtext[:120]}" if result.subtext else "")

        self._clear_options()
        for idx, opt in enumerate(result.options, start=1):
            card = OptionCard(idx, opt)
            card.selected.connect(self.on_option_selected)
            self.options_layout.addWidget(card, 0, idx - 1)

        self.options_area.show()
        self.fold_btn.setText("收起回复")
        self.fold_btn.show()
        self.options_area.verticalScrollBar().setValue(0)
        if self._can_paste():
            destination = "绑定窗口" if self._watcher else "微信"
            self.footer_status.setText(f"点击选项填入{destination}，确认后由你发送")
        else:
            self.footer_status.setText("点击选项仅复制到剪贴板，不会发送")
        self._fit_panel()

    def _on_analysis_failed(self, err_msg: str) -> None:
        if not self._finish_manual():
            return
        self.mood_badge.setText("调用失败")
        self._set_danger_display(0)
        self.detected_label.clear()
        self.subtext_label.setText(f"原因：{err_msg[:230]}")
        self.footer_status.setText("可在设置中切换引擎，或使用模拟演示模式测试")
        self._fit_panel()

    # ------------------------------------------------------------------
    # Option Selection & Feedback Loop
    # ------------------------------------------------------------------
    def _can_paste(self) -> bool:
        if not self.settings.auto_paste:
            return False
        if self._binding is None:
            return not self._manual_copy_only
        # Neither a manual analysis during a pause nor a local trial may
        # redirect a click to the main window or to an unrelated application.
        return self._watcher is not None and not self._binding.demo

    def on_option_selected(self, option: ReplyOption) -> None:
        result = self._last_result
        if result is None or not any(o is option for o in result.options):
            return
        if self._watcher and not self._watcher.is_current(result):
            self._sync_live()
            self.footer_status.setText("消息或窗口已变化，旧选项已失效")
            return
        for i in range(self.options_layout.count()):
            card = self.options_layout.itemAt(i).widget()
            card.mark_chosen(card.option is option)
        clipboard = QApplication.clipboard()
        clipboard.setText(option.reply)
        watcher = self._watcher

        def still_current() -> bool:
            return (
                not self._quitting and self._last_result is result and self._watcher is watcher
                and (watcher is None or watcher.is_current(result))
                and clipboard.ownsClipboard() and clipboard.text() == option.reply
            )

        self._last_chosen_option = option
        self._feedback_context = result.detected_her_message
        self._last_saved_msg_id = None
        if not self._watcher:
            saved = self.storage.add_message(
                profile_id=self.settings.active_profile_id,
                role="me",
                content=option.reply,
                mood=result.mood,
                chosen_style=option.style,
            )
            self._last_saved_msg_id = saved.id

        pasted = False
        if self._can_paste() and option.risk != "high":
            if self._watcher is not None:
                if self._watcher.is_current(result):
                    pasted = paste_to_target(self._binding.target, still_current)
            else:
                target = find_wechat_window()
                if target is not None:
                    pasted = activate_and_paste(target.hwnd, still_current)

        if pasted:
            self.footer_status.setText("已尝试填入，请检查输入框后自行发送")
        elif not clipboard.ownsClipboard() or clipboard.text() != option.reply:
            self.footer_status.setText("剪贴板已变化，未自动粘贴。请重新选择回复。")
        else:
            self.footer_status.setText("已复制，确认目标聊天后按 Ctrl+V 粘贴")

        feedback = self._watcher is None or (self._binding.use_profile and not self._binding.demo)
        self.btn_fb_good.setVisible(feedback)
        self.btn_fb_bad.setVisible(feedback)
        self._fit_panel()

    def _submit_feedback(self, feedback: str) -> None:
        if self._last_saved_msg_id is not None:
            self.storage.update_message_feedback(self._last_saved_msg_id, feedback)

        if self._last_chosen_option is not None:
            category = "成功话术" if feedback == "good" else "翻车教训"
            her_ctx = self._feedback_context or "聊天场景"
            note = f"在「{her_ctx}」时用【{self._last_chosen_option.style}】：“{self._last_chosen_option.reply}”"
            self.storage.add_memory(self.settings.active_profile_id, category, note)

        self.btn_fb_good.setVisible(False)
        self.btn_fb_bad.setVisible(False)
        self._last_saved_msg_id = None
        self._last_chosen_option = None
        self._feedback_context = ""
        self.footer_status.setText("已记录为成功话术" if feedback == "good" else "已记录为翻车教训")
        self._fit_panel()

    # ------------------------------------------------------------------
    # Dialogs & Tray
    # ------------------------------------------------------------------
    @contextmanager
    def _dialog_layer(self, *, native_picker: bool = False):
        """Give the modal UI the foreground without stopping the live session."""
        visible = self.isVisible()
        handle = self.windowHandle() if native_picker else None
        topmost = Qt.WindowType.WindowStaysOnTopHint
        was_topmost = handle is not None and bool(handle.flags() & topmost)
        self._in_dialog = True
        try:
            if not native_picker:
                self.hide()
            elif was_topmost:
                # The Windows picker requires the same visible owner HWND throughout.
                handle.setFlag(topmost, False)
            yield
        finally:
            self._in_dialog = False
            if not self._quitting:
                if was_topmost:
                    handle.setFlag(topmost, True)
                elif not native_picker and visible:
                    self.show()

    def _exec_dialog(self, dialog: QDialog) -> int:
        screen = self.screen()
        dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        dialog.setScreen(screen)
        if not dialog.testAttribute(Qt.WidgetAttribute.WA_Resized):
            dialog.adjustSize()
        area = screen.availableGeometry().adjusted(0, 12, 0, 0)
        dialog.move(dock_point(area, dialog.size(), "top", None))
        with self._dialog_layer():
            return dialog.exec()

    def open_profile_dialog(self) -> None:
        if self._in_dialog:
            return
        dlg = ProfileDialog(self.storage, self.settings, self)
        dlg.profile_updated.connect(lambda _pid: self.footer_status.setText("画像与记忆已更新 ✓"))
        self._exec_dialog(dlg)

    def open_settings_dialog(self) -> None:
        if self._in_dialog:
            return
        dlg = SettingsDialog(self.settings, self, report_path=self.storage.db_path.with_name("live-check.json"))
        if self._exec_dialog(dlg):
            # A new engine did not receive consent to process this conversation.
            previous = self.settings
            self.settings = dlg.get_settings()
            self.storage.save_settings(self.settings)
            engine_changed = any(
                getattr(previous, key) != getattr(self.settings, key)
                for key in ("provider", "model", "effort", "api_base_url", "api_key", "api_model", "active_profile_id")
            )
            if self._binding and engine_changed:
                self._end_binding("引擎设置已更改，请重新选择聊天以开启实时回复")
            self._user_moved = False
            self._update_status_pill()
            self.footer_status.setText(f"已保存设置 · {self._provider_label()}")
            self._poll_windows()
            self._fit_panel()

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.toggle_visibility()

    def quit_app(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._dock_timer.stop()
        self._anim_timer.stop()
        self._detach_watcher()
        if getattr(self, "tray", None):
            self.tray.hide()
        self.hide()
        for watcher in self._retiring:
            watcher.join(timeout=2.5)
        if self._worker is not None and self._worker.isRunning():
            self._worker.finished.connect(QApplication.quit)
            if self._worker.isRunning():
                return
        QApplication.quit()

    def closeEvent(self, event) -> None:
        self.quit_app()
        event.accept()
