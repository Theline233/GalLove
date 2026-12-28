from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterable, Iterator

from .models import (
    MEMORY_CATEGORIES,
    AppSettings,
    ChatMessage,
    ExtractedProfile,
    GirlfriendProfile,
    MemoryItem,
)


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Storage:
    """Local SQLite storage for profiles, memories, chat logs, and app settings."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            root = Path(__file__).resolve().parent.parent
            data_dir = root / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            self.db_path = data_dir / "gallove.db"
        else:
            self.db_path = Path(db_path)
            self.db_path.parent.mkdir(parents=True, exist_ok=True)

        self._init_db()
        self._ensure_default_profile()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    call_her TEXT NOT NULL DEFAULT '宝宝',
                    my_nickname TEXT NOT NULL DEFAULT '我',
                    personality_summary TEXT NOT NULL DEFAULT '',
                    communication_habits TEXT NOT NULL DEFAULT '',
                    effective_strategies TEXT NOT NULL DEFAULT '',
                    taboos TEXT NOT NULL DEFAULT '',
                    my_speaking_style TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id INTEGER NOT NULL,
                    category TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (profile_id) REFERENCES profiles(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    mood TEXT NOT NULL DEFAULT '',
                    chosen_style TEXT NOT NULL DEFAULT '',
                    feedback TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (profile_id) REFERENCES profiles(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

    def _ensure_default_profile(self) -> None:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM profiles").fetchone()
            if row and row["cnt"] > 0:
                return
            now = _now_iso()
            cur = conn.execute(
                """
                INSERT INTO profiles (
                    name, call_her, my_nickname,
                    personality_summary, communication_habits,
                    effective_strategies, taboos, my_speaking_style, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "默认女友档案",
                    "宝宝",
                    "我",
                    "偏感性、重细节，嘴硬心软（请按实际情况修改或导入历史聊天让 AI 自动提炼）。",
                    "真生气时容易回“嗯/哦/没事”；委屈时需要被第一时间看见情绪。",
                    "先抱抱顺毛 + 具体点出她委屈的点 + 给出明确的小行动（如接她/点爱喝的奶茶）。",
                    "避免讲道理、敷衍敷衍、说“你别多想”“冷静一下”“随便你”。",
                    "微信聊天简短自然，一两句话说完，不打官方客服腔，少用句号。",
                    now,
                ),
            )
            profile_id = int(cur.lastrowid)
            seed_memories = [
                ("雷区", "生气时千万别直接反驳或讲逻辑，先接住情绪。"),
                ("习惯", "说“没事”通常表示有点委屈，正在等你再多问一句。"),
            ]
            conn.executemany(
                "INSERT INTO memories (profile_id, category, content, created_at) VALUES (?, ?, ?, ?)",
                [(profile_id, cat, content, now) for cat, content in seed_memories],
            )
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                ("active_profile_id", str(profile_id)),
            )

    # ------------------------------------------------------------------
    # Profiles
    # ------------------------------------------------------------------
    def list_profiles(self) -> list[GirlfriendProfile]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM profiles ORDER BY id ASC").fetchall()
        return [self._row_to_profile(r) for r in rows]

    def get_profile(self, profile_id: int) -> GirlfriendProfile:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM profiles WHERE id = ?", (profile_id,)).fetchone()
            if row is None:
                row = conn.execute("SELECT * FROM profiles ORDER BY id ASC LIMIT 1").fetchone()
        if row is None:
            self._ensure_default_profile()
            return self.list_profiles()[0]
        return self._row_to_profile(row)

    def save_profile(self, profile: GirlfriendProfile) -> GirlfriendProfile:
        now = _now_iso()
        profile.updated_at = now
        with self._connect() as conn:
            if profile.id > 0:
                conn.execute(
                    """
                    UPDATE profiles
                    SET name = ?, call_her = ?, my_nickname = ?,
                        personality_summary = ?, communication_habits = ?,
                        effective_strategies = ?, taboos = ?,
                        my_speaking_style = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        profile.name.strip() or "未命名档案",
                        profile.call_her.strip(),
                        profile.my_nickname.strip(),
                        profile.personality_summary.strip(),
                        profile.communication_habits.strip(),
                        profile.effective_strategies.strip(),
                        profile.taboos.strip(),
                        profile.my_speaking_style.strip(),
                        now,
                        profile.id,
                    ),
                )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO profiles (
                        name, call_her, my_nickname,
                        personality_summary, communication_habits,
                        effective_strategies, taboos, my_speaking_style, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        profile.name.strip() or "新档案",
                        profile.call_her.strip(),
                        profile.my_nickname.strip(),
                        profile.personality_summary.strip(),
                        profile.communication_habits.strip(),
                        profile.effective_strategies.strip(),
                        profile.taboos.strip(),
                        profile.my_speaking_style.strip(),
                        now,
                    ),
                )
                profile.id = int(cur.lastrowid)
        return profile

    def apply_extracted_profile(self, profile_id: int, extracted: ExtractedProfile) -> GirlfriendProfile:
        profile = self.get_profile(profile_id)
        if extracted.personality_summary:
            profile.personality_summary = extracted.personality_summary
        if extracted.communication_habits:
            profile.communication_habits = extracted.communication_habits
        if extracted.effective_strategies:
            profile.effective_strategies = extracted.effective_strategies
        if extracted.taboos:
            profile.taboos = extracted.taboos
        if extracted.my_speaking_style:
            profile.my_speaking_style = extracted.my_speaking_style
        saved = self.save_profile(profile)

        existing = {m.content.strip() for m in self.list_memories(profile_id)}
        for item in extracted.memories:
            category = item.get("category", "习惯").strip()
            if category not in MEMORY_CATEGORIES:
                category = "习惯"
            content = item.get("content", "").strip()
            if content and content not in existing:
                self.add_memory(profile_id, category, content)
                existing.add(content)
        return saved

    @staticmethod
    def _row_to_profile(row: sqlite3.Row) -> GirlfriendProfile:
        return GirlfriendProfile(
            id=int(row["id"]),
            name=row["name"],
            call_her=row["call_her"],
            my_nickname=row["my_nickname"],
            personality_summary=row["personality_summary"],
            communication_habits=row["communication_habits"],
            effective_strategies=row["effective_strategies"],
            taboos=row["taboos"],
            my_speaking_style=row["my_speaking_style"],
            updated_at=row["updated_at"],
        )

    # ------------------------------------------------------------------
    # Memories
    # ------------------------------------------------------------------
    def list_memories(self, profile_id: int) -> list[MemoryItem]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM memories WHERE profile_id = ? ORDER BY id DESC",
                (profile_id,),
            ).fetchall()
        return [
            MemoryItem(
                id=int(r["id"]),
                profile_id=int(r["profile_id"]),
                category=r["category"],
                content=r["content"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def add_memory(self, profile_id: int, category: str, content: str) -> MemoryItem:
        clean_category = category if category in MEMORY_CATEGORIES else "习惯"
        clean_content = content.strip()
        if not clean_content:
            raise ValueError("记忆内容不能为空")
        now = _now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO memories (profile_id, category, content, created_at) VALUES (?, ?, ?, ?)",
                (profile_id, clean_category, clean_content, now),
            )
            mem_id = int(cur.lastrowid)
        return MemoryItem(
            id=mem_id,
            profile_id=profile_id,
            category=clean_category,
            content=clean_content,
            created_at=now,
        )

    def delete_memory(self, memory_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))

    def get_relevant_memories(
        self,
        profile_id: int,
        query_text: str,
        limit: int = 12,
        *,
        require_match: bool = False,
    ) -> list[MemoryItem]:
        """Rank memories by keyword/bigram overlap with query_text, boosted for taboos and recency."""
        memories = self.list_memories(profile_id)
        if len(memories) <= limit and not require_match:
            return memories

        query_lower = (query_text or "").lower().strip()
        tokens = set(re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]{2}", query_lower))
        if len(query_lower) >= 2:
            for i in range(len(query_lower) - 1):
                chunk = query_lower[i : i + 2]
                if not chunk.isspace():
                    tokens.add(chunk)

        if require_match:
            # Automated requests must never fill spare context with unrelated
            # memories, in particular prior feedback containing quoted messages.
            tokens = {token for token in tokens if len(token) >= 2 and token.isalnum()}
            if not tokens:
                return []

        scored: list[tuple[float, int, MemoryItem]] = []
        total = len(memories)
        for idx, mem in enumerate(memories):
            content_lower = mem.content.lower()
            overlap = sum(1 for tok in tokens if tok in content_lower)
            if require_match and (not overlap or mem.category in ("成功话术", "翻车教训")):
                continue
            priority_bonus = 1.5 if mem.category in ("雷区", "翻车教训") else (0.8 if mem.category == "成功话术" else 0.0)
            recency_bonus = (total - idx) / max(total, 1) * 0.5
            score = overlap * 2.0 + priority_bonus + recency_bonus
            scored.append((score, -idx, mem))

        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [item[2] for item in scored[:limit]]

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------
    def add_message(
        self,
        profile_id: int,
        role: str,
        content: str,
        mood: str = "",
        chosen_style: str = "",
        feedback: str = "",
    ) -> ChatMessage:
        clean_role = role if role in ("her", "me", "context") else "context"
        now = _now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO messages (profile_id, role, content, mood, chosen_style, feedback, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (profile_id, clean_role, content.strip(), mood.strip(), chosen_style.strip(), feedback.strip(), now),
            )
            msg_id = int(cur.lastrowid)
        return ChatMessage(
            id=msg_id,
            profile_id=profile_id,
            role=clean_role,
            content=content.strip(),
            mood=mood.strip(),
            chosen_style=chosen_style.strip(),
            feedback=feedback.strip(),
            created_at=now,
        )

    def get_recent_messages(self, profile_id: int, limit: int = 12) -> list[ChatMessage]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM messages WHERE profile_id = ? ORDER BY id DESC LIMIT ?
                ) ORDER BY id ASC
                """,
                (profile_id, limit),
            ).fetchall()
        return [
            ChatMessage(
                id=int(r["id"]),
                profile_id=int(r["profile_id"]),
                role=r["role"],
                content=r["content"],
                mood=r["mood"],
                chosen_style=r["chosen_style"],
                feedback=r["feedback"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def update_message_feedback(self, message_id: int, feedback: str) -> ChatMessage | None:
        clean_fb = feedback if feedback in ("good", "bad", "") else ""
        with self._connect() as conn:
            conn.execute("UPDATE messages SET feedback = ? WHERE id = ?", (clean_fb, message_id))
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        if row is None:
            return None
        return ChatMessage(
            id=int(row["id"]),
            profile_id=int(row["profile_id"]),
            role=row["role"],
            content=row["content"],
            mood=row["mood"],
            chosen_style=row["chosen_style"],
            feedback=row["feedback"],
            created_at=row["created_at"],
        )

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    def load_settings(self) -> AppSettings:
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        raw = {r["key"]: r["value"] for r in rows}

        def _bool(key: str, default: bool) -> bool:
            if key not in raw:
                return default
            return raw[key].lower() in ("1", "true", "yes", "on")

        def _int(key: str, default: int) -> int:
            try:
                return int(raw[key])
            except (KeyError, ValueError):
                return default

        return AppSettings(
            provider=raw.get("provider", "codex"),
            model=raw.get("model", ""),
            effort=raw.get("effort", "low"),
            auto_paste=_bool("auto_paste", True),
            dock_to_wechat=_bool("dock_to_wechat", True),
            dock_position=raw.get("dock_position", "top"),
            capture_mode=raw.get("capture_mode", "region"),
            api_base_url=raw.get("api_base_url", "https://api.openai.com/v1"),
            api_key=raw.get("api_key", ""),
            api_model=raw.get("api_model", "gpt-4o-mini"),
            active_profile_id=_int("active_profile_id", 1),
        )

    def save_settings(self, settings: AppSettings) -> None:
        pairs = {
            "provider": settings.provider,
            "model": settings.model,
            "effort": settings.effort,
            "auto_paste": "1" if settings.auto_paste else "0",
            "dock_to_wechat": "1" if settings.dock_to_wechat else "0",
            "dock_position": settings.dock_position,
            "capture_mode": settings.capture_mode,
            "api_base_url": settings.api_base_url,
            "api_key": settings.api_key,
            "api_model": settings.api_model,
            "active_profile_id": str(settings.active_profile_id),
        }
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                list(pairs.items()),
            )


# ----------------------------------------------------------------------
# Chat History Parsing Helpers
# ----------------------------------------------------------------------
_TIMESTAMP_SENDER_RE = re.compile(
    r"^(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}\s+\d{1,2}:\d{2}(?::\d{2})?)\s+([^:：\s]{1,24})\s*[:：]\s*(.+)$"
)
_SENDER_TIMESTAMP_RE = re.compile(
    r"^([^:：\s]{1,24})\s+\d{4}[-/]\d{1,2}[-/]\d{1,2}\s+\d{1,2}:\d{2}(?::\d{2})?\s*$"
)
_PREFIX_RE = re.compile(r"^([^:：]{1,20})\s*[:：]\s*(.+)$")


def _classify_sender(sender: str, her_name: str, my_name: str) -> str:
    s = sender.strip().lower()
    if her_name and s == her_name.strip().lower():
        return "her"
    if my_name and s == my_name.strip().lower():
        return "me"
    if s in ("她", "女友", "女朋友", "老婆", "宝宝", "her", "girlfriend", "assistant"):
        return "her"
    if s in ("我", "本人", "老公", "me", "self", "user", "i"):
        return "me"
    return "context"


def parse_chat_history(raw_text: str, her_name: str = "", my_name: str = "") -> list[dict[str, str]]:
    """Parse common exported chat logs (JSON, timestamped TXT, or simple prefix lines)."""
    stripped = (raw_text or "").strip()
    if not stripped:
        return []

    # 1. Try JSON array format
    if stripped.startswith("["):
        try:
            data = json.loads(stripped)
            if isinstance(data, list):
                parsed: list[dict[str, str]] = []
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    sender = str(item.get("sender") or item.get("role") or item.get("name") or "")
                    content = str(item.get("content") or item.get("text") or item.get("message") or "").strip()
                    if not content:
                        continue
                    role = _classify_sender(sender, her_name, my_name)
                    if role == "context" and sender:
                        parsed.append({"role": role, "content": f"{sender}: {content}"})
                    else:
                        parsed.append({"role": role, "content": content})
                if parsed:
                    return parsed
        except json.JSONDecodeError:
            pass

    # 2. Line-by-line text parsing
    lines = [line.strip() for line in stripped.splitlines()]
    results: list[dict[str, str]] = []
    pending_role: str | None = None
    pending_sender: str = ""

    for line in lines:
        if not line:
            continue

        # Format: "2026-01-01 20:15:00 张三: 你在干嘛"
        m = _TIMESTAMP_SENDER_RE.match(line)
        if m:
            sender, content = m.group(1), m.group(2).strip()
            role = _classify_sender(sender, her_name, my_name)
            text = content if role != "context" else f"{sender}: {content}"
            results.append({"role": role, "content": text})
            pending_role = None
            continue

        # Format: "张三 2026/01/01 20:15" followed by message on next line
        m = _SENDER_TIMESTAMP_RE.match(line)
        if m:
            pending_sender = m.group(1).strip()
            pending_role = _classify_sender(pending_sender, her_name, my_name)
            continue

        if pending_role is not None:
            text = line if pending_role != "context" else f"{pending_sender}: {line}"
            results.append({"role": pending_role, "content": text})
            pending_role = None
            pending_sender = ""
            continue

        # Format: "她：..." / "我：..." / "<her_name>: ..."
        m = _PREFIX_RE.match(line)
        if m:
            sender, content = m.group(1).strip(), m.group(2).strip()
            # Avoid mis-splitting URLs like "https://..."
            if not content.startswith("//"):
                role = _classify_sender(sender, her_name, my_name)
                if role != "context":
                    results.append({"role": role, "content": content})
                    continue

        results.append({"role": "context", "content": line})

    return results


def format_dialogue_for_prompt(
    messages: Iterable[dict[str, str]],
    her_label: str = "她",
    my_label: str = "我",
    max_chars: int = 12000,
) -> str:
    """Format normalized dialogue entries into compact prompt text."""
    lines: list[str] = []
    for msg in messages:
        role = msg.get("role", "context")
        content = msg.get("content", "").strip()
        if not content:
            continue
        if role == "her":
            lines.append(f"{her_label}: {content}")
        elif role == "me":
            lines.append(f"{my_label}: {content}")
        else:
            lines.append(content)

    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[-max_chars:]
    return text
