from __future__ import annotations

from dataclasses import replace
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from galgame_assistant.live import session
from galgame_assistant.live.types import ChatLine, ReadUnavailable
from galgame_assistant.live.windows import ChatTarget
from galgame_assistant.models import AppSettings, GirlfriendProfile
from galgame_assistant.providers.live import generate_live_replies


def incoming(text: str) -> ChatLine:
    return ChatLine("her", text)


class SessionTests(TestCase):
    def setUp(self):
        self.target = ChatTarget(91, 123, "测试会话", "ChatWnd", 901)
        self.binding = session.Binding(self.target, demo=True)
        self.storage = Mock()
        self.reader = Mock(source="UIA")
        self.reader.read.return_value = (incoming("已有消息"),)
        self.watch = session.LiveSession(self.binding, AppSettings(), self.storage)
        self.addCleanup(self.watch.stop)
        self.clock = self.enterContext(patch.object(session, "monotonic", return_value=0))
        self.verify = self.enterContext(patch.object(session, "validate_target", return_value=object()))
        self.hidden = self.enterContext(patch.object(session, "is_background_only", return_value=False))
        self.generate = self.enterContext(patch.object(
            session, "generate_live_replies", side_effect=generate_live_replies
        ))
        self.assertEqual(self.tick(0).phase, "watching")

    def tick(self, second, *messages):
        self.clock.return_value = second
        self.reader.read.return_value += messages
        return self.watch._read_once(self.reader)

    def complete(self):
        request = self.watch.flow.request
        self.assertIsNotNone(request)
        request.join(2)
        self.assertFalse(request.is_alive())

    def test_batch_is_scoped_and_hidden_uia_works(self):
        self.hidden.return_value = True
        self.assertEqual(self.tick(1, incoming("有空吗")).phase, "collecting")
        self.assertEqual(self.tick(2, incoming("想去看电影")).phase, "collecting")
        self.assertEqual(self.tick(3).phase, "collecting")
        self.generate.assert_not_called()
        self.assertEqual(self.tick(3.5).phase, "generating")
        self.complete()
        view = self.tick(4)
        self.assertEqual(view.phase, "result")
        self.assertEqual(len(view.result.options), 4)
        self.assertEqual(view.result.detected_her_message, "有空吗\n想去看电影")
        self.assertEqual(view, self.tick(5))
        self.generate.assert_called_once()
        settings, prompt, _ = self.generate.call_args.args
        self.assertEqual(settings.provider, "mock")
        self.assertNotIn("已有消息", prompt)
        self.assertNotIn(self.target.title, prompt)
        self.storage.get_profile.assert_not_called()
        self.storage.get_recent_messages.assert_not_called()
        self.reader.read.assert_called_with(True)
        self.assertEqual(self.tick(6, ChatLine("me", "一会儿见")).phase, "watching")
        self.assertIsNone(self.tick(9).result)
        self.generate.assert_called_once()

    def test_new_arrival_cancels_slow_worker_even_if_provider_returns_anyway(self):
        started, cancelled = Event(), Event()

        def delayed(settings, prompt, cancel):
            started.set()
            if cancel.wait(2):
                cancelled.set()
            return generate_live_replies(settings, prompt, Event())

        self.generate.side_effect = delayed
        self.tick(1, incoming("没事"))
        self.tick(3)
        self.assertTrue(started.wait(1))
        self.assertEqual(self.tick(4, incoming("其实想你了")).phase, "collecting")
        self.assertTrue(cancelled.wait(1))
        self.complete()
        self.generate.side_effect = generate_live_replies
        self.assertEqual(self.tick(5).phase, "collecting")
        self.assertEqual(self.tick(6).phase, "generating")
        self.complete()
        result = self.tick(7).result
        self.assertEqual(result.detected_her_message, "没事\n其实想你了")
        self.assertEqual(self.generate.call_count, 2)

    def test_unreadable_or_lost_target_cannot_publish_finished_result(self):
        self.tick(2, incoming("发一条"))
        self.tick(5)
        self.complete()
        self.reader.read.side_effect = ReadUnavailable("暂时不可读")
        self.assertEqual(self.tick(6).phase, "blocked")
        self.reader.read.side_effect = None
        self.verify.side_effect = [object(), None]
        self.assertEqual(self.tick(7).phase, "lost")
        self.storage.add_message.assert_not_called()

    def test_scroll_back_suppresses_stale_display_and_never_generates_from_history(self):
        self.tick(1, incoming("刚到"))
        self.tick(3)
        self.complete()
        original = self.tick(4)
        previous = self.reader.read.return_value
        self.reader.read.return_value = (incoming("更早的一句"),)
        self.assertEqual(self.tick(5).phase, "blocked")
        self.reader.read.return_value = previous
        self.assertEqual(original, self.tick(6))
        self.generate.assert_called_once()

    def test_bad_provider_result_waits_for_explicit_retry(self):
        bad = generate_live_replies(AppSettings(provider="mock"), "测试", Event())
        self.generate.side_effect = [replace(bad, options=bad.options[:1]), bad]
        self.tick(1, incoming("出门吗"))
        self.tick(3)
        self.complete()
        self.watch._view = self.tick(4)
        self.assertEqual(self.watch.view.phase, "error")
        self.assertEqual(self.tick(30).phase, "error")
        self.generate.assert_called_once()
        self.watch.retry()
        self.tick(31)
        self.complete()
        self.assertEqual(self.tick(32).phase, "result")

    def test_error_does_not_leak_chat_or_invoke_automatic_retries(self):
        self.generate.side_effect = RuntimeError("内容不应出现在弹窗")
        self.tick(1, incoming("私人输入"))
        self.tick(3)
        self.complete()
        view = self.tick(4)
        self.assertEqual(view.phase, "error")
        self.assertNotIn("内容不应出现", view.detail)
        self.assertEqual(view, self.tick(80))
        self.generate.assert_called_once()

    def test_profile_opt_in_never_uses_global_recent_history(self):
        self.storage.get_profile.return_value = GirlfriendProfile(id=1, call_her="星星")
        self.storage.get_relevant_memories.return_value = []
        self.watch.binding = replace(self.binding, use_profile=True)
        self.tick(1, incoming("周五见"))
        self.tick(3)
        self.complete()
        self.assertIn("星星", self.generate.call_args.args[1])
        self.storage.get_recent_messages.assert_not_called()
        self.storage.add_message.assert_not_called()

    def test_changed_provider_configuration_ends_session_instead_of_retrying(self):
        self.generate.side_effect = session.LiveProviderError("changed")
        self.tick(1, incoming("今天吃什么"))
        self.tick(3)
        self.complete()
        view = self.tick(4)
        self.assertEqual(view.phase, "lost")
        self.assertIn("重新确认", view.detail)
        self.assertIsNone(view.result)
        self.generate.assert_called_once()

    def test_native_init_denial_stops_watching_instead_of_requesting_again(self):
        self.generate.side_effect = session.LiveProviderError("init_denied", "cli_init", "access_denied")
        self.tick(1, incoming("虚构消息"))
        self.tick(3)
        self.complete()
        view = self.tick(4)
        self.assertEqual(view.phase, "lost")
        self.assertIn("初始化", view.detail)
        self.assertEqual(view.diagnostic, ("init_denied", "access_denied", "cli_init"))
        self.assertIsNone(view.result)

    def test_stop_prevents_an_inflight_call_from_reaching_the_view(self):
        started, cancelled = Event(), Event()

        def wait_for_cancel(settings, prompt, cancel):
            started.set()
            if cancel.wait(2):
                cancelled.set()
            raise InterruptedError

        self.generate.side_effect = wait_for_cancel
        self.tick(1, incoming("还在吗"))
        self.tick(3)
        self.assertTrue(started.wait(1))
        self.watch.stop()
        self.assertTrue(cancelled.wait(1))
        self.complete()
        self.assertEqual(self.watch.view.phase, "stopped")
