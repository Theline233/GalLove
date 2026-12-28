from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from galgame_assistant.models import AppSettings, ExtractedProfile
from galgame_assistant.prompts import (
    PROFILE_EXTRACTION_SCHEMA,
    REPLY_ANALYSIS_SCHEMA,
    build_profile_extraction_prompt,
    build_reply_prompt,
)
from galgame_assistant.providers.agy_cli import build_agy_command
from galgame_assistant.providers.base import ProviderError, extract_json_object, parse_analysis_result
from galgame_assistant.providers.claude_cli import build_claude_command
from galgame_assistant.providers.codex_cli import build_codex_command
from galgame_assistant.providers.mock_provider import MockProvider
from galgame_assistant.storage import (
    Storage,
    format_dialogue_for_prompt,
    parse_chat_history,
)


def _assert_strict_openai_schema(testcase: unittest.TestCase, node: dict, path: str = "$") -> None:
    if node.get("type") == "object":
        testcase.assertIs(
            node.get("additionalProperties"),
            False,
            f"{path} must set additionalProperties=False",
        )
        props = set(node.get("properties", {}).keys())
        req = set(node.get("required", []))
        testcase.assertEqual(
            props,
            req,
            f"{path} required must equal all properties ({props} != {req})",
        )
        for key, child in node.get("properties", {}).items():
            if isinstance(child, dict):
                _assert_strict_openai_schema(testcase, child, f"{path}.{key}")
    elif node.get("type") == "array" and isinstance(node.get("items"), dict):
        _assert_strict_openai_schema(testcase, node["items"], f"{path}[]")


class CoreTests(unittest.TestCase):
    def test_schemas_are_strict(self) -> None:
        _assert_strict_openai_schema(self, REPLY_ANALYSIS_SCHEMA)
        _assert_strict_openai_schema(self, PROFILE_EXTRACTION_SCHEMA)

    def test_storage_crud_and_memory_ranking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            storage = Storage(db_path=db_path)

            profile = storage.get_profile(1)
            self.assertEqual(profile.name, "默认女友档案")

            profile.call_her = "小可爱"
            saved = storage.save_profile(profile)
            self.assertEqual(storage.get_profile(saved.id).call_her, "小可爱")

            # Add memories and test keyword relevance
            storage.add_memory(saved.id, "喜好", "最爱喝去冰杨枝甘露")
            storage.add_memory(saved.id, "雷区", "生气时不要说冷静一下")
            for i in range(15):
                storage.add_memory(saved.id, "近期事件", f"普通日常记录编号 {i}")

            ranked = storage.get_relevant_memories(saved.id, "想买杨枝甘露哄她", limit=5)
            self.assertEqual(len(ranked), 5)
            self.assertTrue(any("杨枝甘露" in m.content for m in ranked))

            # Message + feedback
            msg = storage.add_message(saved.id, "me", "我错了嘛", mood="暗藏委屈", chosen_style="温柔顺毛")
            updated_msg = storage.update_message_feedback(msg.id, "good")
            self.assertIsNotNone(updated_msg)
            self.assertEqual(updated_msg.feedback, "good")

            # Apply extracted profile
            extracted = ExtractedProfile(
                personality_summary="嘴硬心软",
                memories=[{"category": "习惯", "content": "委屈时喜欢发猫猫表情"}],
            )
            applied = storage.apply_extracted_profile(saved.id, extracted)
            self.assertEqual(applied.personality_summary, "嘴硬心软")
            self.assertTrue(any("猫猫表情" in m.content for m in storage.list_memories(saved.id)))

            # Settings round-trip
            s = AppSettings(provider="claude", effort="medium", auto_paste=False, dock_to_wechat=False, active_profile_id=saved.id)
            storage.save_settings(s)
            loaded = storage.load_settings()
            self.assertEqual(loaded.provider, "claude")
            self.assertEqual(loaded.effort, "medium")
            self.assertFalse(loaded.auto_paste)
            self.assertFalse(loaded.dock_to_wechat)

    def test_parse_chat_history_formats(self) -> None:
        # Format 1: timestamped inline
        txt1 = (
            "2026-12-01 20:15:00 小美: 算了没事\n"
            "2026-12-01 20:16:00 阿明: 别呀是不是我惹你了\n"
        )
        p1 = parse_chat_history(txt1, her_name="小美", my_name="阿明")
        self.assertEqual(p1, [{"role": "her", "content": "算了没事"}, {"role": "me", "content": "别呀是不是我惹你了"}])

        # Format 2: sender + timestamp header on previous line
        txt2 = (
            "小美 2026/12/01 20:15\n"
            "哼不想理你\n"
            "阿明 2026/12/01 20:16\n"
            "给你点奶茶\n"
        )
        p2 = parse_chat_history(txt2, her_name="小美", my_name="阿明")
        self.assertEqual(p2[0], {"role": "her", "content": "哼不想理你"})
        self.assertEqual(p2[1], {"role": "me", "content": "给你点奶茶"})

        # Format 3: simple prefixes
        txt3 = "她：今晚不回家\n我：我去接你"
        p3 = parse_chat_history(txt3)
        self.assertEqual(p3[0]["role"], "her")
        self.assertEqual(p3[1]["role"], "me")

        # Format 4: JSON array
        txt4 = '[{"sender": "小美", "content": "饿了"}, {"sender": "我", "text": "马上点"}]'
        p4 = parse_chat_history(txt4, her_name="小美")
        self.assertEqual(len(p4), 2)
        formatted = format_dialogue_for_prompt(p4)
        self.assertIn("她: 饿了", formatted)
        self.assertIn("我: 马上点", formatted)

    def test_extract_json_object(self) -> None:
        self.assertEqual(extract_json_object('{"a": 1}')["a"], 1)
        fenced = "说明文字\n```json\n{\"b\": 2}\n```\n结束"
        self.assertEqual(extract_json_object(fenced)["b"], 2)
        mixed = "日志前缀 {\"c\": 3} 尾巴"
        self.assertEqual(extract_json_object(mixed)["c"], 3)
        with self.assertRaises(ProviderError):
            extract_json_object("no json here")

    def test_cli_command_builders(self) -> None:
        codex_cmd = build_codex_command(
            ["codex.exe"],
            schema_path="s.json",
            output_path="o.json",
            effort="low",
            model="gpt-5-mini",
            image_path="chat.png",
        )
        self.assertIn("--output-schema", codex_cmd)
        self.assertIn("-o", codex_cmd)
        self.assertIn("-i", codex_cmd)
        self.assertIn("-m", codex_cmd)
        self.assertEqual(codex_cmd[-1], "-")

        claude_text_cmd = build_claude_command(["claude"], model="sonnet", has_image=False)
        self.assertIn("--tools", claude_text_cmd)
        claude_img_cmd = build_claude_command(["claude"], model="sonnet", has_image=True)
        self.assertIn("--allowedTools", claude_img_cmd)

        agy_cmd = build_agy_command(["agy"], model="flash")
        self.assertIn("-p", agy_cmd)
        self.assertIn("--model", agy_cmd)

    def test_mock_provider_and_prompt_builders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(db_path=Path(tmp) / "m.db")
            profile = storage.get_profile(1)
            memories = storage.list_memories(profile.id)

            prompt_mad = build_reply_prompt(profile, memories, [], current_text="没事，你忙吧", user_intent="想哄好她")
            mock = MockProvider(delay_seconds=0)
            res_mad = mock.generate_replies(prompt_mad)
            self.assertEqual(len(res_mad.options), 4)
            self.assertGreaterEqual(res_mad.danger_level, 60)

            prompt_normal = build_reply_prompt(profile, memories, [], current_text="今天天气真好")
            res_normal = mock.generate_replies(prompt_normal)
            self.assertEqual(len(res_normal.options), 4)
            self.assertLess(res_normal.danger_level, 40)

            ep = build_profile_extraction_prompt("她: 嘿嘿\n我: 摸摸头")
            extracted = mock.extract_profile(ep)
            self.assertTrue(extracted.personality_summary)
            self.assertGreater(len(extracted.memories), 0)

            # Parse check
            parsed = parse_analysis_result(
                {
                    "detected_her_message": "哦",
                    "mood": "冷淡",
                    "danger_level": 120,
                    "subtext": "生气了",
                    "options": [
                        {"style": "哄", "emoji": "💖", "reply": "抱抱", "affection_delta": 10, "risk": "low", "reason": "稳"}
                    ],
                }
            )
            self.assertEqual(parsed.danger_level, 100)


if __name__ == "__main__":
    unittest.main()
