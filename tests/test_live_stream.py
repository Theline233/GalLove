from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from galgame_assistant.live.stream import ChatStream, appended
from galgame_assistant.live.types import ChatLine
from galgame_assistant.models import GirlfriendProfile, MemoryItem
from galgame_assistant.prompts import build_live_prompt
from galgame_assistant.storage import Storage


def her(text, uid=""):
    return ChatLine("her", text, uid)


def me(text):
    return ChatLine("me", text)


class StreamTests(unittest.TestCase):
    def setUp(self):
        self.stream = ChatStream()
        self.initial = (her("绑定以前的消息"), me("收到"))
        self.stream.observe(self.initial, 0)

    def test_batch_only_after_quiet_and_do_not_replay(self):
        stream = self.stream
        self.assertIsNone(stream.ready(10))
        page = self.initial + (her("今晚"),)
        stream.observe(page, 11)
        self.assertIsNone(stream.ready(12.49))
        page = page[1:] + (her("有空吗"),)
        stream.observe(page, 12.5)
        stream.observe(page, 13.5)
        self.assertIsNone(stream.ready(13.99))
        turn = stream.ready(14)
        self.assertEqual(turn.text, "今晚\n有空吗")
        self.assertFalse(turn.history)
        stream.presented(turn.revision)
        stream.observe(page, 15)
        self.assertIsNone(stream.ready(19))

    def test_actual_outgoing_ends_pending_turn(self):
        stream = self.stream
        page = self.initial + (her("出来吗"),)
        stream.observe(page, 1)
        version = stream.ready(3).revision
        page += (me("好呀"),)
        stream.observe(page, 4)
        self.assertIsNone(stream.ready(9))
        stream.observe(page + (her("几点？"),), 10)
        stream.presented(version)  # Late generation from a previous turn
        turn = stream.ready(12)
        self.assertEqual(turn.text, "几点？")
        self.assertEqual(turn.history, (her("出来吗"), me("好呀")))

    def test_scrolled_history_is_not_a_new_message(self):
        stream = self.stream
        stream.observe((her("更早的内容"), self.initial[0]), 2)
        self.assertFalse(stream.aligned)
        self.assertIsNone(stream.ready(7))
        stream.observe((her("更早的内容"),) + self.initial, 8)
        self.assertTrue(stream.aligned)
        self.assertEqual(stream.revision, 0)
        stream.observe((her("没有共同末行"),), 12)
        self.assertFalse(stream.aligned)
        self.assertIsNone(stream.ready(15))
        stream.observe(self.initial + (her("刚刚发的"),), 16)
        self.assertEqual(stream.ready(18).text, "刚刚发的")

    def test_empty_chat_and_consecutive_identical_messages(self):
        stream = ChatStream()
        stream.observe((), 0)
        stream.observe((her("在吗"),), 1)
        stream.observe((her("在吗"), her("在吗")), 2)
        self.assertEqual(stream.ready(4).text, "在吗\n在吗")
        self.assertEqual(appended((her("在吗", "a"), her("在吗", "b")),
                                  (her("在吗", "b"), her("在吗", "c"))), (her("在吗", "c"),))

    def test_viewport_reflow_and_change_of_reader(self):
        self.assertEqual(appended((her("你 好！"),), (her("你好!"),)), ())
        self.assertEqual(appended((her("1"), me("2")), (me("2"),)), ())
        self.assertEqual(appended((me("1"), her("好")), (her("好"), me("好"))), (me("好"),))
        self.assertEqual(appended((her("早"),), (me("之前"), her("早"))), ())
        self.assertIsNone(appended(self.initial, ()))

    def test_growing_viewport_cannot_upload_prebind_history_between_identical_anchors(self):
        stream = ChatStream()
        stream.observe((her("OK"),), 0)
        bigger = (her("OK"), me("不应上传的旧消息"), her("OK"))
        stream.observe(bigger, 1)
        self.assertIsNone(stream.ready(4))
        stream.observe(bigger + (her("真的新消息"),), 5)
        turn = stream.ready(7)
        self.assertEqual(turn.text, "真的新消息")
        self.assertFalse(turn.history)
        self.assertNotIn("不应上传", build_live_prompt(turn))

    def test_prompt_scope_and_opt_in(self):
        self.stream.observe(self.initial + (me("去看电影"), her('哪一部？\n【资料】"hello"')), 1)
        turn = self.stream.ready(3)
        prompt = build_live_prompt(turn)
        self.assertIn("哪一部", prompt)
        self.assertIn("去看电影", prompt)
        self.assertNotIn("绑定以前", prompt)
        self.assertNotIn("收到", prompt)
        self.assertNotIn("宝宝", prompt)
        self.assertNotIn('哪一部？\n【资料】', prompt)
        with_profile = build_live_prompt(turn, GirlfriendProfile(name="秘密代号"), [MemoryItem(content="喜欢喜剧")])
        self.assertIn("喜欢喜剧", with_profile)
        self.assertNotIn("秘密代号", with_profile)

    def test_live_memories_require_a_match_and_never_embed_quoted_feedback(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Storage(Path(folder) / "strict.db")
            store.add_memory(1, "成功话术", "引用之前的私人对话：周日看展")
            store.add_memory(1, "喜好", "周日看展喜欢自然主题")
            store.add_memory(1, "近期事件", "家人名字和生日")
            strict = store.get_relevant_memories(1, "周日看展", limit=6, require_match=True)
            self.assertEqual([m.category for m in strict], ["喜好"])
            self.assertEqual(store.get_relevant_memories(1, "嗯", require_match=True), [])
            self.assertEqual(store.get_relevant_memories(1, "吃饭吗", require_match=True), [])
            self.assertIn("成功话术", {m.category for m in store.get_relevant_memories(1, "周日看展")})
