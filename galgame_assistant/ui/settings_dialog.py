from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressDialog,
    QPushButton,
    QVBoxLayout,
)

from ..live.check import SAMPLE, EngineCheck, save_check
from ..live.session import LiveView
from ..models import AppSettings
from ..providers import detect_available_clis
from ..providers.live import LiveProviderError, live_config_stamp, validate_live_provider


class SettingsDialog(QDialog):
    """Settings dialog for zero-key CLI providers, docking, and capture behavior."""

    def __init__(self, settings: AppSettings, parent=None, *, report_path: Path | None = None) -> None:
        super().__init__(parent)
        self._report_path = report_path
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
        self.dock_pos_combo.addItem("屏幕顶部居中（默认）", "top")
        self.dock_pos_combo.addItem("贴靠在微信窗口正下方", "bottom")
        self.dock_pos_combo.addItem("贴靠在微信窗口右侧", "right")
        d_idx = self.dock_pos_combo.findData(self._settings.dock_position)
        if d_idx >= 0:
            self.dock_pos_combo.setCurrentIndex(d_idx)
        form.addRow("悬浮窗位置：", self.dock_pos_combo)

        self.auto_paste_chk = QCheckBox("点击选项后自动粘贴到已确认的微信窗口（不发送）")
        self.auto_paste_chk.setChecked(self._settings.auto_paste)
        form.addRow("", self.auto_paste_chk)

        self.dock_chk = QCheckBox("自动定位到微信所在屏幕（关闭后可自由拖动）")
        self.dock_chk.setChecked(self._settings.dock_to_wechat)
        self.dock_chk.toggled.connect(self.dock_pos_combo.setEnabled)
        self.dock_pos_combo.setEnabled(self.dock_chk.isChecked())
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

        self.trial_status = QLabel()
        self.trial_status.setTextFormat(Qt.TextFormat.PlainText)
        self.trial_status.setWordWrap(True)
        self.trial_status.setStyleSheet("color: #c3cdea; font-size: 12px;")
        layout.addWidget(self.trial_status)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMaximumHeight(118)
        self.preview.setAccessibleName("虚构来信的四条回复")
        self.preview.hide()
        layout.addWidget(self.preview)

        btn_row = QHBoxLayout()
        self.test_btn = QPushButton("测试实时引擎")
        self.test_btn.setObjectName("iconBtn")
        self.test_btn.setAutoDefault(False)
        self.test_btn.clicked.connect(self._test_engine)
        btn_row.addWidget(self.test_btn)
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

        for edit in (self.model_edit, self.api_base_edit, self.api_key_edit, self.api_model_edit):
            edit.textChanged.connect(self._clear_trial_status)
        self.effort_combo.currentIndexChanged.connect(self._clear_trial_status)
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
        self._clear_trial_status()

    def _clear_trial_status(self) -> None:
        self.preview.clear()
        self.preview.hide()
        self.trial_status.setToolTip("")
        manual_only = self.provider_combo.currentData() in ("claude", "agy")
        self.test_btn.setEnabled(not manual_only)
        self.trial_status.setText(
            "该引擎仅支持手动分析。实时回复可选 Codex、兼容 API 或模拟演示。"
            if manual_only else "用虚构消息测试 4 条回复，不读取微信。更换引擎后需重新选择聊天。"
        )

    def _form_settings(self) -> AppSettings:
        return replace(
            self._settings,
            provider=str(self.provider_combo.currentData()),
            model=self.model_edit.text().strip(),
            effort=str(self.effort_combo.currentData()),
            capture_mode=str(self.capture_combo.currentData()),
            dock_position=str(self.dock_pos_combo.currentData()),
            auto_paste=self.auto_paste_chk.isChecked(),
            dock_to_wechat=self.dock_chk.isChecked(),
            api_base_url=self.api_base_edit.text().strip() or "https://api.openai.com/v1",
            api_key=self.api_key_edit.text().strip(),
            api_model=self.api_model_edit.text().strip() or "gpt-4o-mini",
        )

    def _confirm_test(self, settings: AppSettings) -> bool:
        where = "本机已登录的 Codex CLI"
        if settings.provider == "openai_api":
            where = urlsplit(settings.api_base_url).hostname
        ask = QMessageBox(self)
        ask.setWindowTitle("测试实时引擎")
        ask.setTextFormat(Qt.TextFormat.PlainText)
        ask.setText(f"向 {where} 提交一次虚构消息「{SAMPLE}」？")
        ask.setInformativeText("不附带微信消息、截图或个人画像。在线调用可能消耗账号额度。本机只记录测试状态、引擎、耗时和条数，不保存正文。")
        ok = ask.addButton("测试一次", QMessageBox.ButtonRole.AcceptRole)
        no = ask.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        ask.setDefaultButton(no)
        ask.exec()
        return ask.clickedButton() is ok

    def _record_check(self, settings: AppSettings, view: LiveView, elapsed: float) -> None:
        """Local, bounded diagnostic receipt for this synthetic self-check only."""
        if self._report_path is None:
            return
        if not save_check(self._report_path, settings, view, elapsed):
            self.trial_status.setText(self.trial_status.text() + "（未保存诊断摘要）")

    def _test_engine(self) -> None:
        settings = self._form_settings()
        self.preview.hide()
        self.trial_status.setToolTip("")
        try:
            validate_live_provider(settings)
            stamp = live_config_stamp(settings)
        except LiveProviderError as exc:
            self.trial_status.setText(str(exc))
            self._record_check(settings, LiveView("preflight", str(exc), diagnostic=(exc.category,)), 0)
            return
        if settings.provider != "mock":
            self._record_check(settings, LiveView("confirming", ""), 0)
            if not self._confirm_test(settings):
                self.trial_status.setText("已取消测试，未调用模型")
                self._record_check(settings, LiveView("cancelled", ""), 0)
                return
        check = EngineCheck(settings, stamp)
        progress = QProgressDialog("正在模拟一条新来信…", "停止测试", 0, 0, self)
        progress.setWindowTitle("测试实时引擎")
        progress.setMinimumWidth(310)
        progress.canceled.connect(check.stop)
        progress.canceled.connect(progress.reject)
        timer = QTimer(progress)
        view = check.view

        def advance() -> None:
            nonlocal view
            previous = view.phase
            view = check.advance()
            if view.phase in ("result", "error", "lost"):
                progress.accept()
            elif view.phase != previous:
                progress.setLabelText(view.detail + "…")
                self._record_check(settings, view, monotonic() - check.started)

        timer.timeout.connect(advance)
        timer.start(100)
        accepted = progress.exec()
        timer.stop()
        elapsed = monotonic() - check.started
        check.stop()
        progress.deleteLater()
        if not accepted:
            view = LiveView("cancelled", "已停止测试")
            self.trial_status.setText(view.detail)
        elif view.result is not None:
            name = "模拟回复" if settings.provider == "mock" else "回复"
            self.trial_status.setText(f"自动生成测试通过  ·  获得 4 条{name}  ·  {elapsed:.1f} 秒")
            self.preview.setPlainText("\n".join(
                f"{i}. {option.reply}" for i, option in enumerate(view.result.options, 1)
            ))
            self.preview.show()
        else:
            self.trial_status.setText(view.detail)
            self.trial_status.setToolTip(" / ".join(view.diagnostic))
        self._record_check(settings, view, elapsed)
        self.adjustSize()

    def _on_save(self) -> None:
        self._settings = self._form_settings()
        self.accept()

    def get_settings(self) -> AppSettings:
        return self._settings
