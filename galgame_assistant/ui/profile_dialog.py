from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..models import MEMORY_CATEGORIES, AppSettings, ExtractedProfile, GirlfriendProfile
from ..prompts import build_profile_extraction_prompt
from ..providers import create_provider
from ..storage import Storage, format_dialogue_for_prompt, parse_chat_history


class _ExtractProfileWorker(QThread):
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, settings: AppSettings, prompt: str) -> None:
        super().__init__()
        self._settings = settings
        self._prompt = prompt

    def run(self) -> None:
        try:
            provider = create_provider(self._settings)
            result = provider.extract_profile(self._prompt)
            self.finished_ok.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))


class ProfileDialog(QDialog):
    """Profile editor, chat-history AI analyzer, and long-term memory viewer."""

    profile_updated = Signal(int)

    def __init__(self, storage: Storage, settings: AppSettings, parent=None) -> None:
        super().__init__(parent)
        self.storage = storage
        self.settings = settings
        self.profile = storage.get_profile(settings.active_profile_id)
        self._worker: _ExtractProfileWorker | None = None

        self.setWindowTitle("女友性格画像 & 记忆库 · GalLove")
        self.resize(660, 560)

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        self.tabs.addTab(self._build_profile_tab(), "💝 性格画像")
        self.tabs.addTab(self._build_import_tab(), "📥 导入聊天提炼")
        self.tabs.addTab(self._build_memory_tab(), "🧠 长期记忆库")

        self._load_profile_into_form(self.profile)
        self._refresh_memory_list()
        self._refresh_history_list()

    # ------------------------------------------------------------------
    # Tab 1: Profile Form
    # ------------------------------------------------------------------
    def _build_profile_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        form = QFormLayout()
        form.setSpacing(8)

        self.name_edit = QLineEdit()
        self.call_her_edit = QLineEdit()
        self.my_nick_edit = QLineEdit()

        self.personality_edit = QPlainTextEdit()
        self.personality_edit.setMaximumHeight(68)

        self.habits_edit = QPlainTextEdit()
        self.habits_edit.setMaximumHeight(68)

        self.strategies_edit = QPlainTextEdit()
        self.strategies_edit.setMaximumHeight(68)

        self.taboos_edit = QPlainTextEdit()
        self.taboos_edit.setMaximumHeight(64)

        self.my_style_edit = QPlainTextEdit()
        self.my_style_edit.setMaximumHeight(64)

        form.addRow("档案名称：", self.name_edit)
        form.addRow("我平时叫她：", self.call_her_edit)
        form.addRow("我的自称/昵称：", self.my_nick_edit)
        form.addRow("她的性格总结：", self.personality_edit)
        form.addRow("表达习惯与信号：", self.habits_edit)
        form.addRow("哄她有效策略：", self.strategies_edit)
        form.addRow("雷区（绝不碰）：", self.taboos_edit)
        form.addRow("我的说话风格：", self.my_style_edit)
        layout.addLayout(form)

        row = QHBoxLayout()
        self.updated_label = QLabel("")
        self.updated_label.setStyleSheet("color: #9da8cd; font-size: 11px;")
        row.addWidget(self.updated_label)
        row.addStretch()

        save_btn = QPushButton("保存画像")
        save_btn.setObjectName("accentBtn")
        save_btn.clicked.connect(self._save_profile)
        row.addWidget(save_btn)
        layout.addLayout(row)
        return widget

    def _load_profile_into_form(self, profile: GirlfriendProfile) -> None:
        self.profile = profile
        self.name_edit.setText(profile.name)
        self.call_her_edit.setText(profile.call_her)
        self.my_nick_edit.setText(profile.my_nickname)
        self.personality_edit.setPlainText(profile.personality_summary)
        self.habits_edit.setPlainText(profile.communication_habits)
        self.strategies_edit.setPlainText(profile.effective_strategies)
        self.taboos_edit.setPlainText(profile.taboos)
        self.my_style_edit.setPlainText(profile.my_speaking_style)
        self.updated_label.setText(f"上次更新：{profile.updated_at}" if profile.updated_at else "")

    def _save_profile(self) -> None:
        self.profile.name = self.name_edit.text()
        self.profile.call_her = self.call_her_edit.text()
        self.profile.my_nickname = self.my_nick_edit.text()
        self.profile.personality_summary = self.personality_edit.toPlainText()
        self.profile.communication_habits = self.habits_edit.toPlainText()
        self.profile.effective_strategies = self.strategies_edit.toPlainText()
        self.profile.taboos = self.taboos_edit.toPlainText()
        self.profile.my_speaking_style = self.my_style_edit.toPlainText()
        self.profile = self.storage.save_profile(self.profile)
        self.updated_label.setText(f"已保存：{self.profile.updated_at}")
        self.profile_updated.emit(self.profile.id)

    # ------------------------------------------------------------------
    # Tab 2: Import Chat History -> AI Extraction
    # ------------------------------------------------------------------
    def _build_import_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setSpacing(8)

        tip = QLabel(
            "粘贴或导入你们的历史聊天文本（支持 .txt / .json，格式如 “她：...” / “我：...” 或带时间戳导出文本）。\n"
            "点击分析会把整理后末尾最多 12000 字交给当前引擎，提炼习惯、雷区和说话风格。"
        )
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #b8c2e0; font-size: 12px;")
        layout.addWidget(tip)

        name_row = QHBoxLayout()
        self.import_her_edit = QLineEdit(self.profile.call_her)
        self.import_her_edit.setPlaceholderText("聊天记录里她的昵称（可选）")
        self.import_my_edit = QLineEdit(self.profile.my_nickname)
        self.import_my_edit.setPlaceholderText("聊天记录里你的昵称（可选）")
        load_btn = QPushButton("选择文件…")
        load_btn.setObjectName("iconBtn")
        load_btn.clicked.connect(self._choose_history_file)

        name_row.addWidget(QLabel("她："))
        name_row.addWidget(self.import_her_edit)
        name_row.addWidget(QLabel("我："))
        name_row.addWidget(self.import_my_edit)
        name_row.addWidget(load_btn)
        layout.addLayout(name_row)

        self.import_text = QPlainTextEdit()
        self.import_text.setPlaceholderText(
            "示例：\n"
            "她：算了没事，你忙你的吧\n"
            "我：别呀宝宝，是不是我刚刚说话太急了\n"
            "她：你每次都只讲道理，哼\n"
            "我：我错了嘛，晚上请你喝杨枝甘露赔罪"
        )
        layout.addWidget(self.import_text, stretch=1)

        action_row = QHBoxLayout()
        self.import_status = QLabel("")
        self.import_status.setStyleSheet("color: #7ee7ff; font-size: 12px;")
        action_row.addWidget(self.import_status)
        action_row.addStretch()

        self.analyze_btn = QPushButton("✨ AI 分析并更新画像")
        self.analyze_btn.setObjectName("accentBtn")
        self.analyze_btn.clicked.connect(self._start_extraction)
        action_row.addWidget(self.analyze_btn)
        layout.addLayout(action_row)
        return widget

    def _choose_history_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择聊天记录文件",
            "",
            "聊天记录 (*.txt *.json *.md);;所有文件 (*.*)",
        )
        if not path:
            return
        try:
            content = Path(path).read_text(encoding="utf-8", errors="replace")
            self.import_text.setPlainText(content)
            self.import_status.setText(f"已载入 {Path(path).name}（{len(content)} 字）")
        except OSError as exc:
            QMessageBox.warning(self, "读取失败", f"无法读取文件：{exc}")

    def _start_extraction(self) -> None:
        raw = self.import_text.toPlainText().strip()
        if len(raw) < 10:
            QMessageBox.information(self, "提示", "请先粘贴或导入至少几句聊天记录。")
            return

        her_name = self.import_her_edit.text().strip()
        my_name = self.import_my_edit.text().strip()
        parsed = parse_chat_history(raw, her_name=her_name, my_name=my_name)
        dialogue = format_dialogue_for_prompt(
            parsed,
            her_label=her_name or "她",
            my_label=my_name or "我",
            max_chars=12000,
        )
        prompt = build_profile_extraction_prompt(dialogue, her_name=her_name, my_name=my_name)

        self.analyze_btn.setEnabled(False)
        self.import_status.setText(f"正在使用 {self.settings.provider} 提炼性格画像，请稍候…")

        self._worker = _ExtractProfileWorker(self.settings, prompt)
        self._worker.finished_ok.connect(self._on_extraction_done)
        self._worker.failed.connect(self._on_extraction_failed)
        self._worker.start()

    def _on_extraction_done(self, extracted: ExtractedProfile) -> None:
        self.analyze_btn.setEnabled(True)
        updated = self.storage.apply_extracted_profile(self.profile.id, extracted)
        self._load_profile_into_form(updated)
        self._refresh_memory_list()
        self.import_status.setText(f"提炼完成 ✓ 已更新画像并写入 {len(extracted.memories)} 条候选记忆")
        self.profile_updated.emit(updated.id)
        self.tabs.setCurrentIndex(0)

    def _on_extraction_failed(self, err_msg: str) -> None:
        self.analyze_btn.setEnabled(True)
        self.import_status.setText("提炼失败")
        QMessageBox.warning(self, "AI 提炼失败", err_msg)

    # ------------------------------------------------------------------
    # Tab 3: Long-term Memories & Recent Messages
    # ------------------------------------------------------------------
    def _build_memory_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setSpacing(8)

        add_row = QHBoxLayout()
        self.mem_cat_combo = QComboBox()
        for cat in MEMORY_CATEGORIES:
            self.mem_cat_combo.addItem(cat, cat)
        self.mem_input = QLineEdit()
        self.mem_input.setPlaceholderText("新增一条记忆，如：最爱喝去冰三分糖杨枝甘露")
        add_btn = QPushButton("添加")
        add_btn.setObjectName("accentBtn")
        add_btn.clicked.connect(self._add_memory)
        del_btn = QPushButton("删除选中")
        del_btn.setObjectName("iconBtn")
        del_btn.clicked.connect(self._delete_selected_memory)

        add_row.addWidget(self.mem_cat_combo)
        add_row.addWidget(self.mem_input, stretch=1)
        add_row.addWidget(add_btn)
        add_row.addWidget(del_btn)
        layout.addLayout(add_row)

        layout.addWidget(QLabel("长期记忆条目（对话时会自动按相关性召回）："))
        self.mem_list = QListWidget()
        layout.addWidget(self.mem_list, stretch=2)

        layout.addWidget(QLabel("近期助手记录与反馈："))
        self.history_list = QListWidget()
        layout.addWidget(self.history_list, stretch=1)
        return widget

    def _refresh_memory_list(self) -> None:
        self.mem_list.clear()
        for mem in self.storage.list_memories(self.profile.id):
            item = QListWidgetItem(f"[{mem.category}] {mem.content}")
            item.setData(256, mem.id)
            self.mem_list.addItem(item)

    def _refresh_history_list(self) -> None:
        self.history_list.clear()
        for msg in reversed(self.storage.get_recent_messages(self.profile.id, limit=25)):
            role_label = {"her": "她", "me": "我"}.get(msg.role, "背景")
            fb = " 👍" if msg.feedback == "good" else (" 👎" if msg.feedback == "bad" else "")
            style = f" ({msg.chosen_style})" if msg.chosen_style else ""
            self.history_list.addItem(f"[{msg.created_at[5:16]}] {role_label}{style}: {msg.content}{fb}")

    def _add_memory(self) -> None:
        content = self.mem_input.text().strip()
        if not content:
            return
        cat = str(self.mem_cat_combo.currentData())
        self.storage.add_memory(self.profile.id, cat, content)
        self.mem_input.clear()
        self._refresh_memory_list()
        self.profile_updated.emit(self.profile.id)

    def _delete_selected_memory(self) -> None:
        item = self.mem_list.currentItem()
        if item is None:
            return
        mem_id = item.data(256)
        if mem_id is not None:
            self.storage.delete_memory(int(mem_id))
            self._refresh_memory_list()
            self.profile_updated.emit(self.profile.id)
