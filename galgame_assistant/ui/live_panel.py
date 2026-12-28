from __future__ import annotations

from urllib.parse import urlsplit

from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)

from ..live.session import Binding, LiveView
from ..live.types import CaptureDenied
from ..live.windows import list_chat_targets, validate_target
from ..models import AppSettings
from ..providers import ProviderError
from ..providers.live import validate_live_provider


def _label(text: str, name: str) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName(name)
    label.setWordWrap(True)
    return label


def _button(text: str, title: str, primary: bool = False) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName("accentBtn" if primary else "iconBtn")
    button.setAutoDefault(False)
    button.setToolTip(title)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


def pick_window_grant(parent: QWidget, binding: Binding):
    """Only called from an explicit click. Windows owns the consent UI."""
    from ..live.grant import check_grant

    try:
        from winrt import runtime
        from winrt.runtime.interop import initialize_with_window
        from winrt.windows.foundation import AsyncStatus
        from winrt.windows.graphics.capture import GraphicsCapturePicker

        runtime.init_apartment(runtime.ApartmentType.SINGLE_THREADED)
        try:
            picker = GraphicsCapturePicker()
            initialize_with_window(picker, int(parent.winId()))
            op = picker.pick_single_item_async()
            # Keep the Qt/STA dispatcher running while the OS picker is active.
            loop = QEventLoop()
            poll = QTimer()
            poll.timeout.connect(lambda: loop.quit() if op.status != AsyncStatus.STARTED else None)
            poll.start(80)
            loop.exec()
            poll.stop()
            if op.status == AsyncStatus.STARTED:
                op.cancel()
                return None
            if op.status == AsyncStatus.CANCELED:
                return None
            item = op.get_results()
            if item is not None:
                check_grant(item, binding.target)
            return item
        finally:
            runtime.uninit_apartment()
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        raise CaptureDenied("无法打开系统选窗或未获授权，已停止读取。") from exc


class BindChatDialog(QDialog):
    """Selection is local. No reader is created until the user confirms."""

    def __init__(self, settings: AppSettings, profile_name: str, parent: QWidget):
        super().__init__(parent)
        self.setWindowTitle("选择独立聊天 · GalLove")
        self.setMinimumWidth(440)
        self.resize(460, 458)
        self.settings = settings
        self.binding: Binding | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(_label("选择独立聊天", "bindTitle"), 1)
        self.refresh = _button("刷新", "重新查找已打开的独立聊天窗口")
        top.addWidget(self.refresh)
        layout.addLayout(top)
        layout.addWidget(_label("在微信会话列表双击对方，打开独立窗口并停在最新消息处。请只选择一对一聊天，不要选择群聊。", "bindHelp"))
        self.list = QListWidget()
        self.list.setObjectName("targetList")
        self.list.setMinimumHeight(96)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.list.setAccessibleName("独立聊天窗口")
        layout.addWidget(self.list, 1)

        form = QHBoxLayout()
        form.addWidget(QLabel("读取方式"))
        self.mode = QComboBox()
        self.mode.addItem("Windows 选窗授权 · 推荐微信 4.x", "picker")
        self.mode.addItem("自动 · 优先读屏，必要时本机识别", "auto")
        self.mode.addItem("仅读屏接口 · 尝试最小化读取", "uia")
        form.addWidget(self.mode, 1)
        layout.addLayout(form)

        self.profile = QCheckBox()
        short_name = self.profile.fontMetrics().elidedText(profile_name, Qt.TextElideMode.ElideRight, 180)
        self.profile.setText(f"结合「{short_name.replace('&', '&&')}」的画像和相关记忆")
        self.profile.setToolTip("默认不使用其他聊天中的资料。开启后，可以将主动反馈保存至这个档案。")
        layout.addWidget(self.profile)
        self.demo = QCheckBox("仅本机试读 · 使用模拟回复，不调用在线模型")
        self.demo.setChecked(settings.provider == "mock")
        self.demo.setVisible(settings.provider != "mock")
        layout.addWidget(self.demo)

        self.notice = _label("", "privacyNote")
        layout.addWidget(self.notice)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = _button("取消", "返回悬浮窗")
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.start = _button("开启实时回复", "开始跟随选中的聊天窗口", True)
        self.start.clicked.connect(self._confirm)
        actions.addWidget(self.start)
        layout.addLayout(actions)
        self.list.currentRowChanged.connect(self._update_state)
        self.mode.currentIndexChanged.connect(self._update_state)
        self.refresh.clicked.connect(self._reload)
        self.demo.toggled.connect(self._update_state)
        self.profile.toggled.connect(self._update_state)
        self._reload()

    def _reload(self) -> None:
        self.list.clear()
        targets = list_chat_targets()
        for target in targets:
            title = target.title
            if sum(other.title == title for other in targets) > 1:
                title += f"   ·   窗口 {target.hwnd}"
            row = QListWidgetItem(title)
            row.setToolTip(title)
            row.setData(Qt.ItemDataRole.UserRole, target)
            self.list.addItem(row)
        if not targets:
            row = QListWidgetItem("未找到独立聊天。打开聊天窗口后点「刷新」。")
            row.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(row)
        self._update_state()

    def _update_state(self) -> None:
        item = self.list.currentItem()
        selectable = item is not None and item.data(Qt.ItemDataRole.UserRole) is not None
        self.start.setEnabled(selectable)
        demo = self.demo.isChecked()
        picker = self.mode.currentData() == "picker"
        if demo:
            self.start.setText("选窗并试读" if picker else "开始本机试读")
            self.notice.setText("只在本机识别选中窗口的新文字，使用预设回复，不会联网或发送消息。")
            return
        self.start.setText("选窗并开启" if picker else "开启实时回复")
        try:
            validate_live_provider(self.settings)
        except ProviderError as exc:
            self.start.setEnabled(False)
            self.notice.setText(str(exc))
            return
        engine = self.settings.provider.capitalize()
        if self.settings.provider == "openai_api":
            engine = urlsplit(self.settings.api_base_url).hostname or "已配置的 API"
        elif self.settings.provider == "codex":
            engine += "（沿用本机 CLI 配置）"
        extra = "、所选画像和相关记忆" if self.profile.isChecked() else ""
        self.notice.setText(
            f"新来信、本次跟随的近期对话{extra}将交给 {engine} 处理。"
            "不上传截图，不自动发送。"
        )

    def _confirm(self) -> None:
        item = self.list.currentItem()
        target = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not target or not self.start.isEnabled():
            return
        if validate_target(target) is None:
            self._reload()
            self.notice.setText("选中的窗口已经变化，请重新选择。")
            return
        mode = self.mode.currentData()
        self.binding = Binding(
            target,
            mode="auto" if mode == "picker" else mode,
            use_profile=self.profile.isChecked(),
            demo=self.demo.isChecked(),
            use_picker=mode == "picker",
        )
        self.accept()


class LiveBar(QFrame):
    """Persistent, visible scope and stop controls for automatic reading."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("liveBar")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 0, 12, 0)
        row.setSpacing(7)
        self.dot = QFrame()
        self.dot.setFixedSize(8, 8)
        row.addWidget(self.dot)
        self.name = _label("", "watchName")
        self.name.setWordWrap(False)
        self.note = _label("", "watchNote")
        row.addWidget(self.name)
        row.addWidget(self.note, 1)
        self.choose = _button("选择聊天", "跟随一个微信独立聊天窗口", True)
        self.back = _button("置后", "将已选聊天放到其他窗口后面，不最小化")
        self.grant = _button("授权窗口", "在 Windows 的选窗器中只选择已绑定的独立聊天", True)
        self.retry = _button("重试", "为这组消息重新请求一次回复")
        self.pause = _button("暂停", "停止读取并取消当前生成。继续时只看之后的新消息。")
        self.stop = _button("结束", "停止读取，解除绑定并清空本次实时对话")
        for button in (self.choose, self.back, self.grant, self.retry, self.pause, self.stop):
            row.addWidget(button)
        self.update_state(None, None)

    def update_state(self, binding: Binding | None, view: LiveView | None) -> None:
        paused = binding is not None and view is None
        phase = view.phase if view else ("paused" if paused else "idle")
        self.choose.setVisible(binding is None)
        self.pause.setVisible(binding is not None and phase != "permission")
        self.stop.setVisible(binding is not None)
        self.back.setVisible(binding is not None and not paused and phase not in ("error", "permission"))
        self.grant.setVisible(phase == "permission")
        self.retry.setVisible(phase == "error")
        self.pause.setText("继续" if paused else "暂停")
        color = "#ff8cba" if binding is None else "#5be3b4"
        if phase in ("blocked", "error", "paused", "lost", "permission"):
            color = "#f6be76"
        self.dot.setStyleSheet(f"background: {color}; border-radius: 4px;")
        if binding is None:
            self.name.setText("实时回复")
            self.name.setToolTip("")
            self.note.setText(view.detail if view else "新消息到达时自动生成 4 条回复")
            return
        title = binding.target.title
        self.name.setToolTip(title)
        short = self.name.fontMetrics().elidedText(title, Qt.TextElideMode.ElideMiddle, 116)
        via = f"  ·  {view.source}" if view and view.source else ""
        self.name.setText(f"{short}{via}")
        self.note.setText("已暂停，继续后只读新消息" if paused else view.detail)
