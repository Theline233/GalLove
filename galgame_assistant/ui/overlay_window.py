from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QPoint, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QProgressBar,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from ..capture import capture_window
from ..models import AnalysisResult, AppSettings, ReplyOption
from ..prompts import build_reply_prompt
from ..providers import create_provider
from ..storage import Storage
from ..win32_utils import (
    HOTKEY_ID_CAPTURE,
    HOTKEY_ID_CLIPBOARD,
    HOTKEY_ID_TOGGLE,
    WindowInfo,
    activate_and_paste,
    find_wechat_window,
    get_foreground_window_info,
)
from .profile_dialog import ProfileDialog
from .settings_dialog import SettingsDialog
from .snip_overlay import SnipOverlay
from .styles import GALGAME_QSS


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
    """Clickable Galgame branch choice card."""

    selected = Signal(object)

    def __init__(self, index: int, option: ReplyOption, parent=None) -> None:
        super().__init__(parent)
        self.option = option
        self.setObjectName("optionCard")
        self.setProperty("risk", option.risk)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(4)

        top_row = QHBoxLayout()
        top_row.setSpacing(6)

        idx_label = QLabel(f"[{index}]")
        idx_label.setObjectName("indexBadge")
        top_row.addWidget(idx_label)

        style_label = QLabel(f"{option.emoji} {option.style}")
        style_label.setObjectName("styleLabel")
        top_row.addWidget(style_label)

        top_row.addStretch()

        delta_sign = "+" if option.affection_delta >= 0 else ""
        delta_color = "#4be39b" if option.affection_delta > 0 else ("#ff6b6b" if option.affection_delta < 0 else "#cbd5f5")
        delta_bg = "rgba(75,227,155,34)" if option.affection_delta > 0 else ("rgba(255,107,107,38)" if option.affection_delta < 0 else "rgba(255,255,255,20)")
        delta_label = QLabel(f"好感 {delta_sign}{option.affection_delta}")
        delta_label.setStyleSheet(
            f"color: {delta_color}; background: {delta_bg}; border-radius: 7px;"
            "padding: 1px 7px; font-size: 10px; font-weight: 700;"
        )
        top_row.addWidget(delta_label)
        layout.addLayout(top_row)

        reply_label = QLabel(option.reply)
        reply_label.setObjectName("replyLabel")
        reply_label.setWordWrap(True)
        layout.addWidget(reply_label)

        if option.reason:
            reason_label = QLabel(f"↳ {option.reason}")
            reason_label.setObjectName("reasonLabel")
            reason_label.setWordWrap(True)
            layout.addWidget(reason_label)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(self.option)
        super().mouseReleaseEvent(event)


class GalgameOverlayWindow(QWidget):
    """Translucent always-on-top Galgame option panel docked near WeChat."""

    def __init__(self, storage: Storage, settings: AppSettings) -> None:
        super().__init__()
        self.storage = storage
        self.settings = settings
        self.setStyleSheet(GALGAME_QSS)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumWidth(460)
        self.resize(520, 340)

        self._drag_offset: QPoint | None = None
        self._user_moved = False
        self._last_target_window: WindowInfo | None = None
        self._docked_wechat = False
        self._worker: AnalysisWorker | None = None
        self._snip_overlay: SnipOverlay | None = None
        self._last_result: AnalysisResult | None = None
        self._last_saved_msg_id: int | None = None
        self._last_chosen_option: ReplyOption | None = None
        self._loading_dots = 0

        self._build_ui()
        self._setup_tray()
        self._setup_timers()
        self._update_status_pill()
        self._show_welcome_state()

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
        root.setContentsMargins(0, 0, 0, 10)
        root.setSpacing(8)

        # Header Bar (draggable)
        self.header = QFrame()
        self.header.setObjectName("headerBar")
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(12, 7, 8, 7)
        header_layout.setSpacing(6)

        brand = QLabel("✦ GalLove")
        brand.setObjectName("brandLabel")
        header_layout.addWidget(brand)

        self.status_pill = QLabel("准备就绪")
        self.status_pill.setObjectName("statusPill")
        header_layout.addWidget(self.status_pill)

        header_layout.addStretch()

        self.btn_capture = QPushButton("📷 截屏")
        self.btn_capture.setObjectName("iconBtn")
        self.btn_capture.setToolTip("截取聊天区域并生成选项 (Alt+G)")
        self.btn_capture.clicked.connect(self.trigger_capture)

        self.btn_clip = QPushButton("📋 剪贴板")
        self.btn_clip.setObjectName("iconBtn")
        self.btn_clip.setToolTip("读取剪贴板里的对话并分析 (Alt+C)")
        self.btn_clip.clicked.connect(self.trigger_clipboard)

        self.btn_input = QPushButton("✏️ 输入")
        self.btn_input.setObjectName("iconBtn")
        self.btn_input.setToolTip("展开/收起手动输入与意图栏")
        self.btn_input.clicked.connect(self._toggle_input_bar)

        self.btn_profile = QPushButton("💝 画像")
        self.btn_profile.setObjectName("iconBtn")
        self.btn_profile.setToolTip("管理女友性格画像、导入历史聊天、查看长期记忆")
        self.btn_profile.clicked.connect(self.open_profile_dialog)

        self.btn_settings = QPushButton("⚙️")
        self.btn_settings.setObjectName("iconBtn")
        self.btn_settings.setToolTip("设置（切换 Codex / Claude / Agy / API）")
        self.btn_settings.clicked.connect(self.open_settings_dialog)

        self.btn_hide = QPushButton("—")
        self.btn_hide.setObjectName("iconBtn")
        self.btn_hide.setToolTip("隐藏到系统托盘 (Alt+H)")
        self.btn_hide.clicked.connect(self.hide)

        self.btn_quit = QPushButton("✕")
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
            header_layout.addWidget(btn)

        root.addWidget(self.header)

        # Inner content padding wrapper
        body = QVBoxLayout()
        body.setContentsMargins(12, 0, 12, 0)
        body.setSpacing(8)
        root.addLayout(body)

        # Collapsible quick-input bar
        self.input_bar = QFrame()
        input_layout = QVBoxLayout(self.input_bar)
        input_layout.setContentsMargins(0, 0, 0, 0)
        input_layout.setSpacing(6)

        row1 = QHBoxLayout()
        self.her_text_edit = QLineEdit()
        self.her_text_edit.setPlaceholderText("她说的话（直接粘贴，或留空点“截屏”）")
        self.her_text_edit.returnPressed.connect(self.trigger_manual_analyze)
        row1.addWidget(self.her_text_edit, stretch=1)

        self.btn_go = QPushButton("生成选项")
        self.btn_go.setObjectName("accentBtn")
        self.btn_go.clicked.connect(self.trigger_manual_analyze)
        row1.addWidget(self.btn_go)
        input_layout.addLayout(row1)

        self.intent_edit = QLineEdit()
        self.intent_edit.setPlaceholderText("我的补充意图（可选，如：今晚要加班不能陪她，但想好好哄）")
        self.intent_edit.returnPressed.connect(self.trigger_manual_analyze)
        input_layout.addWidget(self.intent_edit)

        self.input_bar.setVisible(False)
        body.addWidget(self.input_bar)

        # Mood / Subtext Banner
        self.mood_banner = QFrame()
        self.mood_banner.setObjectName("moodBanner")
        mb_layout = QVBoxLayout(self.mood_banner)
        mb_layout.setContentsMargins(10, 8, 10, 8)
        mb_layout.setSpacing(5)

        mb_top = QHBoxLayout()
        self.mood_badge = QLabel("待分析")
        self.mood_badge.setObjectName("moodBadge")
        mb_top.addWidget(self.mood_badge)

        danger_lbl = QLabel("危险度")
        danger_lbl.setStyleSheet("color: #9ba5c9; font-size: 11px;")
        mb_top.addWidget(danger_lbl)

        self.danger_bar = QProgressBar()
        self.danger_bar.setObjectName("dangerBar")
        self.danger_bar.setRange(0, 100)
        self.danger_bar.setValue(0)
        self.danger_bar.setTextVisible(False)
        self.danger_bar.setFixedWidth(120)
        mb_top.addWidget(self.danger_bar)

        self.danger_value = QLabel("0%")
        self.danger_value.setStyleSheet("color: #4be39b; font-size: 11px; font-weight: 700;")
        mb_top.addWidget(self.danger_value)
        mb_top.addStretch()
        mb_layout.addLayout(mb_top)

        self.detected_label = QLabel("")
        self.detected_label.setObjectName("detectedLabel")
        self.detected_label.setWordWrap(True)
        mb_layout.addWidget(self.detected_label)

        self.subtext_label = QLabel("")
        self.subtext_label.setObjectName("subtextLabel")
        self.subtext_label.setWordWrap(True)
        mb_layout.addWidget(self.subtext_label)

        body.addWidget(self.mood_banner)

        # Options container
        self.options_layout = QVBoxLayout()
        self.options_layout.setSpacing(6)
        body.addLayout(self.options_layout)

        # Footer status + feedback buttons
        footer = QHBoxLayout()
        self.footer_status = QLabel("点击选项自动复制并粘贴到聊天框（绝不自动回车发送）")
        self.footer_status.setObjectName("footerStatus")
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
        body.addLayout(footer)

    def _setup_tray(self) -> None:
        self.tray = QSystemTrayIcon(_make_tray_icon(), self)
        self.tray.setToolTip("GalLove · Galgame 恋爱回复助手")
        menu = QMenu()
        menu.addAction("显示 / 隐藏 (Alt+H)", self.toggle_visibility)
        menu.addAction("📷 截屏分析 (Alt+G)", self.trigger_capture)
        menu.addAction("📋 剪贴板分析 (Alt+C)", self.trigger_clipboard)
        menu.addSeparator()
        menu.addAction("💝 女友画像 & 记忆库", self.open_profile_dialog)
        menu.addAction("⚙️ 设置", self.open_settings_dialog)
        menu.addSeparator()
        menu.addAction("退出", self.quit_app)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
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
        dock_text = "已贴靠微信" if (self.settings.dock_to_wechat and self._docked_wechat) else "自由悬浮"
        self.status_pill.setText(f"{dock_text} · {self._provider_label()}")

    def _clear_options(self) -> None:
        while self.options_layout.count():
            item = self.options_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _show_welcome_state(self) -> None:
        self._clear_options()
        self.mood_badge.setText("待机中")
        self._set_danger_display(0)
        self.detected_label.setText("快捷键：Alt+G 截屏读微信  |  Alt+C 读剪贴板  |  Alt+H 隐藏/显示")
        self.subtext_label.setText("内心独白：先点上方“截屏”或“输入”，也可以去“画像”导入历史聊天让 AI 更懂她。")
        self.adjustSize()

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
            self.her_text_edit.setFocus()
        self.adjustSize()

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

    def _poll_windows(self) -> None:
        fg = get_foreground_window_info(exclude_pid=os.getpid())
        if fg is not None:
            self._last_target_window = fg

        if not self.settings.dock_to_wechat or not self.isVisible() or self._drag_offset is not None:
            if self._docked_wechat:
                self._docked_wechat = False
                self._update_status_pill()
            return

        wechat = find_wechat_window()
        if wechat is None:
            if self._docked_wechat:
                self._docked_wechat = False
                self._update_status_pill()
            return

        self._last_target_window = wechat
        if not self._docked_wechat:
            self._docked_wechat = True
            self._update_status_pill()

        if self._user_moved:
            return

        screen = QGuiApplication.primaryScreen()
        dpr = screen.devicePixelRatio() if screen else 1.0
        wx = int(round(wechat.left / dpr))
        wy = int(round(wechat.top / dpr))
        ww = int(round(wechat.width / dpr))
        wh = int(round(wechat.height / dpr))

        avail = screen.availableGeometry() if screen else self.geometry()
        my_w = max(self.width(), 480)
        my_h = self.height()

        if self.settings.dock_position == "right":
            target_x = wx + ww + 8
            target_y = wy + max(0, wh - my_h)
            if target_x + my_w > avail.right():
                target_x = max(avail.left(), wx - my_w - 8)
        else:
            target_x = wx + max(0, (ww - my_w) // 2)
            target_y = wy + wh + 6
            if target_y + my_h > avail.bottom():
                # Clamp softly near bottom edge of WeChat if screen has no room below
                target_y = max(avail.top(), avail.bottom() - my_h - 4)

        target_x = max(avail.left(), min(target_x, avail.right() - my_w))
        target_y = max(avail.top(), min(target_y, avail.bottom() - my_h))

        if abs(self.x() - target_x) > 3 or abs(self.y() - target_y) > 3:
            self.move(target_x, target_y)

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
        if self.isVisible():
            self.hide()
        else:
            self._user_moved = False
            self.show()
            self.raise_()

    def trigger_capture(self) -> None:
        if self._worker and self._worker.isRunning():
            return

        if self.settings.capture_mode == "window":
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
        self._snip_overlay = SnipOverlay()
        self._snip_overlay.captured.connect(self._on_region_captured)
        self._snip_overlay.cancelled.connect(self._on_region_cancelled)
        self._snip_overlay.show()

    def _on_region_captured(self, png_path: str) -> None:
        self.show()
        self.raise_()
        self._start_analysis(current_text=self.her_text_edit.text().strip(), image_path=png_path, cleanup_image=True)

    def _on_region_cancelled(self) -> None:
        self.show()
        self.raise_()
        self.footer_status.setText("已取消截屏")

    def trigger_clipboard(self) -> None:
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
        if self._worker and self._worker.isRunning():
            return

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

        self.btn_fb_good.setVisible(False)
        self.btn_fb_bad.setVisible(False)
        self.btn_capture.setEnabled(False)
        self.btn_clip.setEnabled(False)
        self.btn_go.setEnabled(False)
        self.mood_badge.setText("分析中")
        self.detected_label.setText(f"正在调用 {self._provider_label()} 读取语境…" if not image_path else f"正在用 {self._provider_label()} 识别截图与表情包…")
        self.subtext_label.setText("正在读取她的心思.")
        self._loading_dots = 1
        self._anim_timer.start()

        self._worker = AnalysisWorker(
            settings=self.settings,
            prompt=prompt,
            image_path=image_path,
            cleanup_image=cleanup_image,
        )
        self._worker.finished_ok.connect(self._on_analysis_ok)
        self._worker.failed.connect(self._on_analysis_failed)
        self._worker.start()

    def _tick_loading_anim(self) -> None:
        self._loading_dots = (self._loading_dots % 3) + 1
        self.subtext_label.setText("正在读取她的心思" + "." * self._loading_dots)

    def _on_analysis_ok(self, result: AnalysisResult) -> None:
        self._anim_timer.stop()
        self.btn_capture.setEnabled(True)
        self.btn_clip.setEnabled(True)
        self.btn_go.setEnabled(True)
        self._last_result = result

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
        self._last_result = result
        self.mood_badge.setText(result.mood)
        self._set_danger_display(result.danger_level)
        self.detected_label.setText(f"识别到：{result.detected_her_message}" if result.detected_her_message else "")
        self.subtext_label.setText(f"💭 潜台词：{result.subtext}" if result.subtext else "")

        self._clear_options()
        for idx, opt in enumerate(result.options, start=1):
            card = OptionCard(idx, opt)
            card.selected.connect(self.on_option_selected)
            self.options_layout.addWidget(card)

        self.footer_status.setText("点击任意选项自动填充（不自动发送）")
        self.adjustSize()

    def _on_analysis_failed(self, err_msg: str) -> None:
        self._anim_timer.stop()
        self.btn_capture.setEnabled(True)
        self.btn_clip.setEnabled(True)
        self.btn_go.setEnabled(True)
        self.mood_badge.setText("调用失败")
        self._set_danger_display(0)
        self.subtext_label.setText(f"原因：{err_msg}")
        self.footer_status.setText("可在 ⚙️ 设置里切换 Claude / 模拟演示模式测试")
        self.adjustSize()

    # ------------------------------------------------------------------
    # Option Selection & Feedback Loop
    # ------------------------------------------------------------------
    def on_option_selected(self, option: ReplyOption) -> None:
        QApplication.clipboard().setText(option.reply)
        self._last_chosen_option = option

        mood = self._last_result.mood if self._last_result else ""
        saved = self.storage.add_message(
            profile_id=self.settings.active_profile_id,
            role="me",
            content=option.reply,
            mood=mood,
            chosen_style=option.style,
        )
        self._last_saved_msg_id = saved.id

        pasted = False
        if self.settings.auto_paste:
            target = find_wechat_window() or self._last_target_window
            if target is not None:
                pasted = activate_and_paste(target.hwnd)

        if pasted:
            self.footer_status.setText("已填充到输入框 ✓ — 请扫一眼微调后自己按回车发送")
        else:
            self.footer_status.setText("已复制到剪贴板 ✓ — 切到聊天框 Ctrl+V 即可发送")

        self.btn_fb_good.setVisible(True)
        self.btn_fb_bad.setVisible(True)

    def _submit_feedback(self, feedback: str) -> None:
        if self._last_saved_msg_id is not None:
            self.storage.update_message_feedback(self._last_saved_msg_id, feedback)

        if self._last_chosen_option is not None:
            category = "成功话术" if feedback == "good" else "翻车教训"
            her_ctx = self._last_result.detected_her_message if self._last_result else "聊天场景"
            note = f"在「{her_ctx}」时用【{self._last_chosen_option.style}】：“{self._last_chosen_option.reply}”"
            self.storage.add_memory(self.settings.active_profile_id, category, note)

        self.btn_fb_good.setVisible(False)
        self.btn_fb_bad.setVisible(False)
        self.footer_status.setText("已记入长期记忆库 ✓ 下次会更懂她" if feedback == "good" else "已避雷记录 ✓ 下次会避开这类话术")

    # ------------------------------------------------------------------
    # Dialogs & Tray
    # ------------------------------------------------------------------
    def open_profile_dialog(self) -> None:
        dlg = ProfileDialog(self.storage, self.settings, self)
        dlg.profile_updated.connect(lambda _pid: self.footer_status.setText("画像与记忆已更新 ✓"))
        dlg.exec()

    def open_settings_dialog(self) -> None:
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec():
            self.settings = dlg.get_settings()
            self.storage.save_settings(self.settings)
            self._user_moved = False
            self._update_status_pill()
            self.footer_status.setText(f"已切换引擎：{self._provider_label()}")

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.toggle_visibility()

    def quit_app(self) -> None:
        self._dock_timer.stop()
        self._anim_timer.stop()
        if self.tray:
            self.tray.hide()
        QApplication.quit()
