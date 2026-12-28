from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from ..models import AppSettings
from ..providers import detect_available_clis


class SettingsDialog(QDialog):
    """Settings dialog for zero-key CLI providers, docking, and capture behavior."""

    def __init__(self, settings: AppSettings, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("设置 · GalLove")
        self.setMinimumWidth(460)
        self._settings = AppSettings(**settings.__dict__)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # CLI detection banner
        clis = detect_available_clis()
        cli_status_parts = [
            f"codex {'✓' if clis.get('codex') else '✗'}",
            f"claude {'✓' if clis.get('claude') else '✗'}",
            f"agy {'✓' if clis.get('agy') else '✗'}",
        ]
        cli_label = QLabel("本机免 Key CLI 检测：" + "   |   ".join(cli_status_parts))
        cli_label.setStyleSheet(
            "background: rgba(126,231,255,24); border: 1px solid rgba(126,231,255,70);"
            "border-radius: 8px; padding: 8px; color: #b9f3ff; font-size: 12px;"
        )
        layout.addWidget(cli_label)

        form = QFormLayout()
        form.setSpacing(10)

        self.provider_combo = QComboBox()
        self.provider_combo.addItem("Codex CLI（免 API Key，推荐）", "codex")
        self.provider_combo.addItem("Claude CLI（免 API Key）", "claude")
        self.provider_combo.addItem("Antigravity CLI · agy（免 API Key）", "agy")
        self.provider_combo.addItem("OpenAI 兼容 API（需填 Key）", "openai_api")
        self.provider_combo.addItem("模拟演示模式（秒出结果，离线测试）", "mock")
        idx = self.provider_combo.findData(self._settings.provider)
        if idx >= 0:
            self.provider_combo.setCurrentIndex(idx)
        self.provider_combo.currentIndexChanged.connect(self._update_field_states)
        form.addRow("AI 引擎：", self.provider_combo)

        self.model_edit = QLineEdit(self._settings.model)
        self.model_edit.setPlaceholderText("留空使用 CLI 默认模型（如 gpt-5-mini / sonnet）")
        form.addRow("CLI 模型覆盖：", self.model_edit)

        self.effort_combo = QComboBox()
        self.effort_combo.addItem("low（最快，推荐）", "low")
        self.effort_combo.addItem("medium（均衡）", "medium")
        self.effort_combo.addItem("high（更细腻，稍慢）", "high")
        e_idx = self.effort_combo.findData(self._settings.effort)
        if e_idx >= 0:
            self.effort_combo.setCurrentIndex(e_idx)
        form.addRow("Codex 思考强度：", self.effort_combo)

        self.capture_combo = QComboBox()
        self.capture_combo.addItem("拖拽框选聊天区域（最准、推荐）", "region")
        self.capture_combo.addItem("一键截取整个微信窗口", "window")
        c_idx = self.capture_combo.findData(self._settings.capture_mode)
        if c_idx >= 0:
            self.capture_combo.setCurrentIndex(c_idx)
        form.addRow("截屏模式：", self.capture_combo)

        self.dock_pos_combo = QComboBox()
        self.dock_pos_combo.addItem("贴靠在微信窗口正下方", "bottom")
        self.dock_pos_combo.addItem("贴靠在微信窗口右侧", "right")
        d_idx = self.dock_pos_combo.findData(self._settings.dock_position)
        if d_idx >= 0:
            self.dock_pos_combo.setCurrentIndex(d_idx)
        form.addRow("悬浮贴靠位置：", self.dock_pos_combo)

        self.auto_paste_chk = QCheckBox("点击选项后自动切回原窗口并粘贴 (Ctrl+V，绝不自动发送)")
        self.auto_paste_chk.setChecked(self._settings.auto_paste)
        form.addRow("", self.auto_paste_chk)

        self.dock_chk = QCheckBox("自动吸附跟随 PC 微信窗口")
        self.dock_chk.setChecked(self._settings.dock_to_wechat)
        form.addRow("", self.dock_chk)

        # Optional OpenAI-compatible API fields
        self.api_base_edit = QLineEdit(self._settings.api_base_url)
        self.api_base_edit.setPlaceholderText("https://api.openai.com/v1")
        form.addRow("API Base URL：", self.api_base_edit)

        self.api_key_edit = QLineEdit(self._settings.api_key)
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText("仅 OpenAI 兼容 API 模式需要")
        form.addRow("API Key：", self.api_key_edit)

        self.api_model_edit = QLineEdit(self._settings.api_model)
        self.api_model_edit.setPlaceholderText("gpt-4o-mini / deepseek-chat / qwen-plus")
        form.addRow("API 模型名：", self.api_model_edit)

        layout.addLayout(form)

        hint = QLabel("全局快捷键：Alt+G 截屏分析   |   Alt+C 读剪贴板分析   |   Alt+H 显示/隐藏悬浮条")
        hint.setStyleSheet("color: #9da8cd; font-size: 11px;")
        layout.addWidget(hint)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton("取消")
        cancel_btn.setObjectName("iconBtn")
        cancel_btn.clicked.connect(self.reject)

        save_btn = QPushButton("保存设置")
        save_btn.setObjectName("accentBtn")
        save_btn.clicked.connect(self._on_save)

        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        layout.addLayout(btn_row)

        self._update_field_states()

    def _update_field_states(self) -> None:
        provider = self.provider_combo.currentData()
        is_api = provider == "openai_api"
        is_codex = provider == "codex"
        self.api_base_edit.setEnabled(is_api)
        self.api_key_edit.setEnabled(is_api)
        self.api_model_edit.setEnabled(is_api)
        self.model_edit.setEnabled(not is_api and provider != "mock")
        self.effort_combo.setEnabled(is_codex)

    def _on_save(self) -> None:
        self._settings.provider = str(self.provider_combo.currentData())
        self._settings.model = self.model_edit.text().strip()
        self._settings.effort = str(self.effort_combo.currentData())
        self._settings.capture_mode = str(self.capture_combo.currentData())
        self._settings.dock_position = str(self.dock_pos_combo.currentData())
        self._settings.auto_paste = self.auto_paste_chk.isChecked()
        self._settings.dock_to_wechat = self.dock_chk.isChecked()
        self._settings.api_base_url = self.api_base_edit.text().strip() or "https://api.openai.com/v1"
        self._settings.api_key = self.api_key_edit.text().strip()
        self._settings.api_model = self.api_model_edit.text().strip() or "gpt-4o-mini"
        self.accept()

    def get_settings(self) -> AppSettings:
        return self._settings
