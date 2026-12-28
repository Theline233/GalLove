"""Offline interaction tests: synthetic target, simulated clipboard, no keystrokes."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QRect, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from galgame_assistant.live import check, session
from galgame_assistant.live.stream import ChatStream
from galgame_assistant.live.types import CaptureDenied, ChatLine
from galgame_assistant.live.windows import ChatTarget
from galgame_assistant.models import AnalysisResult, AppSettings, ReplyOption
from galgame_assistant.storage import Storage
from galgame_assistant.ui import live_panel, overlay_window as ui, settings_dialog
from galgame_assistant.win32_utils import WindowInfo


class LiveUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        base = self.enterContext(tempfile.TemporaryDirectory())
        self.storage = Storage(Path(base) / "test.db")
        self.settings = AppSettings(provider="mock", dock_to_wechat=False)
        self.target = ChatTarget(111, 201, "虚构的测试窗口", "ChatWnd", 892)
        self.info = WindowInfo(111, self.target.title, "ChatWnd", 0, 0, 500, 800)
        self.reader = Mock(source="UIA")
        self.reader.read.return_value = (ChatLine("me", "昨天的记录"),)
        self.enterContext(patch.object(session, "WindowReader", return_value=self.reader))
        self.enterContext(patch.object(session, "validate_target", return_value=self.info))
        self.enterContext(patch.object(session, "is_background_only", return_value=False))
        self.enterContext(patch.object(session.LiveSession, "interval", 0.08))
        self.enterContext(patch.object(session.LiveSession, "recovery_interval", 0.08))
        self.enterContext(patch.object(session, "ChatStream", side_effect=lambda: ChatStream(quiet_seconds=0.12)))
        self.windows = self.enterContext(patch.object(live_panel, "list_chat_targets", return_value=[self.target]))
        self.enterContext(patch.object(live_panel, "validate_target", return_value=self.info))
        self.valid = self.enterContext(patch.object(ui, "validate_target", return_value=self.info))
        self.enterContext(patch.object(ui, "is_background_only", return_value=False))
        self.enterContext(patch.object(ui.GalgameOverlayWindow, "_setup_tray"))
        self.clip = self.enterContext(patch.object(ui, "QApplication")).clipboard.return_value
        self.clip.ownsClipboard.return_value = True
        self.clip.setText.side_effect = lambda value: setattr(self.clip.text, "return_value", value)
        self.paste = self.enterContext(patch.object(ui, "paste_to_target", return_value=True))
        self.back = self.enterContext(patch.object(ui, "send_to_back", return_value=True))
        self.manual_paste = self.enterContext(patch.object(ui, "activate_and_paste"))
        self.main = self.enterContext(patch.object(ui, "find_wechat_window", return_value=None))
        self.w = ui.GalgameOverlayWindow(self.storage, self.settings)
        self.w._dock_timer.stop()
        self.w.show()
        self.addCleanup(self.cleanup_window)
        QTest.qWait(15)

    def cleanup_window(self):
        self.w.stop_watching()
        self.w.hide()
        for thread in self.w._retiring:
            thread.join(2)
            self.assertFalse(thread.is_alive())
        if self.w._worker is not None:
            self.assertTrue(self.w._worker.wait(3000))
        self.w.deleteLater()
        self.app.processEvents()

    def wait_for(self, predicate):
        deadline = time.monotonic() + 3
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(25)
        self.assertTrue(predicate(), repr(self.w._seen_view))
        QTest.qWait(10)

    def run_dialog(self, opener, inspect):
        # Fail in the test runner, not inside a nested Qt event loop.
        errors = []
        seen = []

        def interact():
            dialog = self.app.activeModalWidget()
            seen.append(dialog)
            try:
                inspect(dialog)
            except Exception as exc:
                errors.append(exc)
            finally:
                if dialog is not None and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(25, interact)
        opener()
        self.assertEqual(len(seen), 1)
        if errors:
            raise errors[0]

    def start_demo(self):
        def choose():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, live_panel.BindChatDialog):
                dialog.list.setCurrentRow(0)
                dialog.mode.setCurrentIndex(dialog.mode.findData("auto"))
                dialog.start.click()

        QTimer.singleShot(0, choose)
        self.w.live_bar.choose.click()
        self.wait_for(lambda: self.w._seen_view and self.w._seen_view.phase == "watching")
        self.assertFalse(self.w._last_result)

    def receive(self):
        self.reader.read.return_value += (ChatLine("her", "没事，你忙吧"),)
        self.wait_for(lambda: self.w.options_layout.count() == 4)
        return self.w.options_layout.itemAt(0).widget()

    def test_empty_picker_and_explicit_choice(self):
        self.windows.return_value = []
        dialog = live_panel.BindChatDialog(self.settings, "模拟档案", self.w)
        self.assertFalse(dialog.start.isEnabled())
        self.windows.return_value = [self.target]
        dialog.refresh.click()
        self.assertFalse(dialog.start.isEnabled())
        dialog.list.setCurrentRow(0)
        self.assertTrue(dialog.start.isEnabled())
        self.reader.read.assert_not_called()
        dialog.reject()
        self.assertIsNone(dialog.binding)

    def test_top_row_stays_in_place_when_replies_arrive_fold_and_reopen(self):
        self.w.settings.dock_to_wechat = True
        self.w._poll_windows()
        self.start_demo()
        initial = self.w.pos()
        area = self.w.screen().availableGeometry()
        self.assertEqual(initial.y(), area.top())
        self.assertLessEqual(abs(self.w.geometry().center().x() - area.center().x()), 1)
        self.w.move(12, 230)
        self.w._user_moved = True
        self.receive()
        self.w._poll_windows()
        self.assertEqual(self.w.pos(), initial)
        self.assertEqual(self.w.options_layout.count(), 4)
        height = self.w.height()
        self.w.fold_btn.click()
        self.wait_for(lambda: self.w.height() < height)
        self.assertEqual(self.w.pos(), initial)
        self.assertTrue(self.w.options_area.isHidden())
        self.assertTrue(self.w.live_bar.pause.isVisible())
        self.w.move(12, 230)
        self.w._user_moved = True
        self.w.fold_btn.click()
        self.wait_for(lambda: self.w.height() == height)
        self.assertEqual(self.w.pos(), initial)
        self.w.toggle_visibility()
        self.w.toggle_visibility()
        self.assertEqual(self.w.pos(), initial)

    def test_ribbon_card_order_wrapping_selection_and_reflow(self):
        def layout(width):
            self.w._work_area = QRect(0, 0, width + 24, 900)
            self.w.setFixedWidth(width)
            self.w._fit_panel()
            QTest.qWait(30)
            return [self.w.options_layout.itemAt(i).widget() for i in range(4)]

        replies = ["很高兴认识你", "今天怎么样呀", "周末要不要一起去看展？", "好呀，看看这个 " + "abc" * 22]
        result = AnalysisResult("你好", "友好问候", 0, "打个招呼", [
            ReplyOption("自然接话", "🌻", reply, 6, reason="接住这句话") for reply in replies
        ])
        self.w.render_analysis_result(result)
        cards = layout(1104)
        self.assertEqual([c.option.reply for c in cards], replies)
        self.assertEqual(len({c.y() for c in cards}), 1)
        self.assertEqual(len({c.height() for c in cards}), 1)
        self.assertTrue(all(a.geometry().right() < b.x() for a, b in zip(cards, cards[1:])))
        self.assertEqual(self.w.options_area.horizontalScrollBar().maximum(), 0)
        self.assertEqual(self.w.options_area.verticalScrollBar().maximum(), 0)
        for i, card in enumerate(cards):
            QTest.mouseClick(card.reply_label, Qt.MouseButton.LeftButton)
            self.clip.setText.assert_called_with(replies[i])
            self.assertEqual([j for j, other in enumerate(cards) if other.property("chosen")], [i])
        self.assertGreater(cards[-1].reply_label.minimumHeight(), cards[0].reply_label.minimumHeight())
        height = self.w.height()
        compact = layout(552)
        self.assertEqual(len({c.x() for c in compact}), 2)
        self.assertEqual(len({c.y() for c in compact}), 2)
        self.assertEqual(layout(1104), cards)
        self.assertEqual(self.w.height(), height)

    def test_user_drag_remains_until_show_and_top_setting_is_selectable(self):
        self.w.settings.dock_to_wechat = True
        self.w.move(9, 180)
        self.w._user_moved = True
        self.w._poll_windows()
        self.assertEqual(self.w.y(), 180)
        self.w.toggle_visibility()
        self.w.toggle_visibility()
        self.assertEqual(self.w.y(), self.w.screen().availableGeometry().top())
        dialog = settings_dialog.SettingsDialog(self.w.settings, self.w)
        self.assertEqual(dialog.dock_pos_combo.currentData(), "top")
        self.assertEqual({dialog.dock_pos_combo.itemData(i) for i in range(3)}, {"top", "bottom", "right"})
        dialog.reject()

    def test_dialog_owns_the_overlap_and_restores_top_after_drag(self):
        self.w.settings.dock_to_wechat = True
        area = self.w.screen().availableGeometry()

        def inspect(dialog):
            self.assertIsInstance(dialog, kind)
            self.assertFalse(self.w.isVisible())
            self.assertTrue(dialog.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
            frame = dialog.frameGeometry()
            self.assertIn(frame.top() - area.top(), range(0, 25))
            self.assertLessEqual(abs(frame.center().x() - area.center().x()), 3)
            overlap = frame.intersected(old_frame)
            self.assertFalse(overlap.isEmpty())
            self.assertIs(self.app.topLevelAt(overlap.center()), dialog)
            self.w._reveal()
            self.w.toggle_visibility()
            self.w.handle_hotkey(ui.HOTKEY_ID_CLIPBOARD)
            self.w._poll_windows()
            self.assertFalse(self.w.isVisible())
            self.clip.text.assert_not_called()

        for button, kind in ((self.w.live_bar.choose, live_panel.BindChatDialog),
                             (self.w.btn_settings, settings_dialog.SettingsDialog),
                             (self.w.btn_profile, ui.ProfileDialog)):
            with self.subTest(dialog=kind.__name__):
                self.w.move(self.w.x(), area.top() + 250)
                self.w._user_moved = True
                old_frame = self.w.frameGeometry()
                self.run_dialog(button.click, inspect)
                self.assertTrue(self.w.isVisible())
                self.assertEqual(self.w.y(), area.top())

    def test_modal_does_not_lose_live_replies_or_change_free_and_tray_state(self):
        self.start_demo()
        self.w.move(17, 122)
        self.w._user_moved = True
        before = self.w.pos()

        def receive_in_background(dialog):
            self.receive()
            self.assertFalse(self.w.isVisible())
            self.assertIs(self.app.activeModalWidget(), dialog)

        self.run_dialog(self.w.btn_settings.click, receive_in_background)
        self.assertTrue(self.w.options_area.isVisible())
        self.assertEqual(self.w.options_layout.count(), 4)
        self.assertEqual(self.w.pos(), before)
        self.w.hide()
        self.run_dialog(self.w.open_settings_dialog, lambda dialog: self.assertTrue(dialog.isVisible()))
        self.assertFalse(self.w.isVisible())
        self.assertIsNotNone(self.w._watcher)
        self.paste.assert_not_called()

    def test_bind_pause_resume_and_stop(self):
        self.start_demo()
        self.w.live_bar.back.click()
        self.back.assert_called_once_with(self.target)
        collapsed = self.w.height()
        first = self.receive()
        self.assertGreater(self.w.height(), collapsed)
        QTest.mouseClick(first, Qt.MouseButton.LeftButton)
        self.clip.setText.assert_called_once_with(first.option.reply)
        self.paste.assert_not_called()
        self.manual_paste.assert_not_called()
        self.assertEqual(self.storage.get_recent_messages(1), [])
        self.w.live_bar.pause.click()
        self.wait_for(lambda: self.w.height() <= collapsed + 25)
        self.assertIsNone(self.w._watcher)
        self.assertEqual(self.w.options_layout.count(), 0)
        self.reader.read.return_value += (ChatLine("her", "暂停期间的消息"),)
        self.w.live_bar.pause.click()
        self.wait_for(lambda: self.w._seen_view and self.w._seen_view.phase == "watching")
        self.assertIsNone(self.w._last_result)
        self.w.live_bar.stop.click()
        self.assertIsNone(self.w._binding)
        self.assertTrue(self.w.live_bar.choose.isVisible())

    def test_no_foreground_switch_or_plaintext_notification_when_hidden(self):
        self.start_demo()
        with patch.object(self.w, "_notify_hidden") as notify:
            self.w.toggle_visibility()
            self.receive()
            self.assertFalse(self.w.isVisible())
            self.assertNotIn("你忙吧", str(notify.call_args))
            self.assertNotIn(self.target.title, str(notify.call_args))
            self.assertTrue(notify.called)
            self.w.toggle_visibility()
            self.assertTrue(self.w.options_area.isVisible())
        self.paste.assert_not_called()

    def test_minimized_window_requires_a_user_click_to_restore(self):
        self.start_demo()
        with patch.object(ui, "restore_behind", return_value=True) as restore:
            ui.is_background_only.return_value = True
            self.reader.read.side_effect = session.ReadUnavailable("请还原独立聊天")
            self.wait_for(lambda: self.w.live_bar.back.text() == "还原并置后")
            restore.assert_not_called()
            self.w.live_bar.back.click()
            restore.assert_called_once_with(self.target)
            self.back.assert_not_called()
            ui.is_background_only.return_value = False
            self.reader.read.side_effect = None
            self.wait_for(lambda: self.w.live_bar.back.text() == "置后")
            self.assertIsNone(self.w._last_result)

    def test_window_loss_invalidates_old_visible_card(self):
        self.start_demo()
        old = self.receive().option
        self.valid.return_value = None
        self.w._poll_windows()
        self.assertIsNone(self.w._binding)
        self.w.on_option_selected(old)
        self.clip.setText.assert_not_called()
        self.paste.assert_not_called()
        self.manual_paste.assert_not_called()
        self.main.assert_not_called()

    def test_only_exact_target_is_used_for_live_paste(self):
        # Exercise real-mode UI policy without ever constructing a live network client.
        self.w._begin_watching(session.Binding(self.target, use_profile=True))
        self.wait_for(lambda: self.w._seen_view and self.w._seen_view.phase == "watching")
        first = self.receive()
        QTest.mouseClick(first, Qt.MouseButton.LeftButton)
        self.paste.assert_called_once()
        pasted_target, still_valid = self.paste.call_args.args
        self.assertEqual(pasted_target, self.target)
        self.assertTrue(still_valid())
        self.clip.text.return_value = "被其他应用替换"
        self.assertFalse(still_valid())
        self.main.assert_not_called()
        self.manual_paste.assert_not_called()
        self.assertEqual(self.storage.get_recent_messages(1), [])
        self.reader.read.return_value += (ChatLine("me", "这是最后发送的内容"),)
        self.wait_for(lambda: self.w.options_layout.count() == 0)
        self.assertTrue(self.w.btn_fb_good.isVisible())
        self.w.btn_fb_good.click()
        self.assertEqual(self.storage.list_memories(1)[0].category, "成功话术")

    def test_late_manual_result_after_losing_target_is_discarded(self):
        self.start_demo()
        self.main.return_value = WindowInfo(222, "微信", "WeChatMainWndForPC", 0, 0, 640, 800)
        self.w.btn_input.click()
        self.w.her_text_edit.setText("不会粘贴到主窗口")
        self.w.btn_go.click()
        self.assertTrue(self.w._manual_busy())
        self.valid.return_value = None
        self.w._poll_windows()
        self.wait_for(lambda: not self.w._manual_busy())
        self.assertIsNone(self.w._last_result)
        self.assertEqual(self.w.options_layout.count(), 0)
        self.assertEqual(self.storage.get_recent_messages(1), [])
        self.clip.setText.assert_not_called()
        self.manual_paste.assert_not_called()

    def test_manual_mode_during_live_pauses_and_does_not_redirect_paste(self):
        self.start_demo()
        self.w.btn_input.click()
        self.w.her_text_edit.setText("今天天气不错")
        self.w.btn_go.click()
        self.wait_for(lambda: self.w._last_result is not None)
        self.assertIsNone(self.w._watcher)
        self.assertIsNotNone(self.w._binding)
        self.w.on_option_selected(self.w._last_result.options[0])
        self.paste.assert_not_called()
        self.manual_paste.assert_not_called()
        self.assertEqual(len(self.storage.get_recent_messages(1)), 2)

    def test_switching_engine_releases_binding(self):
        self.start_demo()

        def change_provider(dialog):
            dialog.provider_combo.setCurrentIndex(dialog.provider_combo.findData("codex"))
            dialog._on_save()

        self.run_dialog(self.w.open_settings_dialog, change_provider)
        self.assertIsNone(self.w._watcher)
        self.assertIsNone(self.w._binding)
        self.assertIn("重新选择", self.w.live_bar.note.text())

    def test_permission_denied_stops_reads_until_user_grant(self):
        self.reader.read.side_effect = CaptureDenied("需要授权")
        self.w._begin_watching(session.Binding(self.target, demo=True))
        self.wait_for(lambda: self.w.live_bar.grant.isVisible())
        self.assertFalse(self.w._live_timer.isActive())
        self.w._watcher.join(1)
        self.assertFalse(self.w._watcher.is_alive())
        with patch.object(ui, "pick_window_grant", return_value=None):
            self.w.live_bar.grant.click()
        self.assertIn("未授权", self.w.footer_status.text())
        self.reader.read.assert_called_once()
        self.reader.read.side_effect = None
        with patch.object(ui, "pick_window_grant", return_value=object()):
            self.w.live_bar.grant.click()
        self.wait_for(lambda: self.w._seen_view and self.w._seen_view.phase == "watching")
        self.assertIsNone(self.w._last_result)

    def test_picker_first_does_not_fall_back_when_cancelled(self):
        binding = session.Binding(self.target, demo=True, use_picker=True)
        with patch.object(ui, "pick_window_grant", return_value=None) as choose:
            self.w._begin_watching(binding)
            choose.assert_called_once_with(self.w, self.w._binding)
        self.assertIsNone(self.w._watcher)
        self.reader.read.assert_not_called()
        self.assertIn("未授权", self.w.footer_status.text())
        self.assertTrue(self.w.live_bar.grant.isVisible())
        self.w.live_bar.stop.click()
        self.assertIsNone(self.w._binding)

    def test_native_picker_keeps_owner_but_removes_topmost_until_return(self):
        hwnd = self.w.winId()
        topmost = Qt.WindowType.WindowStaysOnTopHint

        def deny(owner, _binding):
            self.assertEqual(owner.winId(), hwnd)
            self.assertTrue(owner.isVisible())
            self.assertFalse(owner.windowHandle().flags() & topmost)
            owner.handle_hotkey(ui.HOTKEY_ID_TOGGLE)
            self.assertTrue(owner.isVisible())
            raise CaptureDenied("选窗已取消")

        with patch.object(ui, "pick_window_grant", side_effect=deny):
            self.w._begin_watching(session.Binding(self.target, demo=True, use_picker=True))
        self.assertEqual(self.w.winId(), hwnd)
        self.assertTrue(self.w.windowHandle().flags() & topmost)
        self.assertTrue(self.w.live_bar.grant.isEnabled())
        self.assertFalse(self.w._in_dialog)
        self.assertEqual(self.w.footer_status.text(), "选窗已取消")
        self.reader.read.assert_not_called()

    def test_changed_cli_route_while_user_is_picking_does_not_start_a_reader(self):
        self.w.settings = AppSettings(provider="codex", dock_to_wechat=False)
        binding = session.Binding(self.target, use_picker=True)
        with patch.object(ui, "pick_window_grant", return_value=object()), patch.object(
            ui, "live_config_stamp", side_effect=[("old",), ("changed",)]
        ):
            self.w._begin_watching(binding)
        self.assertIsNone(self.w._binding)
        self.assertIn("接入配置已更改", self.w.live_bar.note.text())
        self.reader.read.assert_not_called()

    def test_settings_probe_sends_only_a_sample_after_confirmation(self):
        report = self.storage.db_path.with_name("live-check.json")
        dialog = settings_dialog.SettingsDialog(self.settings, self.w, report_path=report)
        dialog.test_btn.click()
        self.assertIn("获得 4 条模拟回复", dialog.trial_status.text())
        self.assertEqual(len(dialog.preview.toPlainText().splitlines()), 4)
        sample = json.loads(report.read_text(encoding="utf8"))
        self.assertEqual((sample["status"], sample["distinct_replies"]), ("result", 4))
        self.assertNotIn("周末要不要", report.read_text(encoding="utf8"))
        self.assertNotIn(dialog.preview.toPlainText().splitlines()[0][3:], report.read_text(encoding="utf8"))
        dialog.provider_combo.setCurrentIndex(dialog.provider_combo.findData("openai_api"))
        dialog.api_base_edit.setText("http://127.0.0.1:1/v1")
        dialog.api_key_edit.setText("fake-test-only")
        with patch.object(dialog, "_confirm_test", return_value=False), patch.object(
            check, "generate_live_replies"
        ) as provider:
            dialog.test_btn.click()
            provider.assert_not_called()
        with patch.object(dialog, "_confirm_test", return_value=True), patch.object(
            check, "generate_live_replies", side_effect=session.LiveProviderError("network")
        ) as provider:
            dialog.test_btn.click()
            provider.assert_called_once()
            prompt = provider.call_args.args[1]
            self.assertIn("周末要不要一起去看展", prompt)
            self.assertIn("【本次对话】[]", prompt)
            self.assertIn("【可选画像】{}", prompt)
            self.assertNotIn(self.target.title, prompt)
            self.assertIn("网络", dialog.trial_status.text())
            safe = report.read_text(encoding="utf8")
            self.assertEqual(json.loads(safe)["diagnostic"], ["network"])
            self.assertNotIn("fake-test-only", safe)
            self.assertNotIn("127.0.0.1", safe)
        self.reader.read.assert_not_called()
        self.assertTrue(dialog.preview.isHidden())
        self.assertEqual(dialog.get_settings().provider, "mock")
        dialog.reject()
