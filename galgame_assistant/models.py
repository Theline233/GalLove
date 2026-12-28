from __future__ import annotations

from dataclasses import dataclass, field


MEMORY_CATEGORIES = (
    "喜好",
    "雷区",
    "习惯",
    "近期事件",
    "成功话术",
    "翻车教训",
)

RISK_LEVELS = ("low", "medium", "high")


@dataclass
class GirlfriendProfile:
    id: int = 0
    name: str = "默认女友档案"
    call_her: str = "宝宝"
    my_nickname: str = "我"
    personality_summary: str = ""
    communication_habits: str = ""
    effective_strategies: str = ""
    taboos: str = ""
    my_speaking_style: str = ""
    updated_at: str = ""


@dataclass
class MemoryItem:
    id: int = 0
    profile_id: int = 0
    category: str = "习惯"
    content: str = ""
    created_at: str = ""


@dataclass
class ChatMessage:
    id: int = 0
    profile_id: int = 0
    role: str = "context"  # "her" | "me" | "context"
    content: str = ""
    mood: str = ""
    chosen_style: str = ""
    feedback: str = ""  # "" | "good" | "bad"
    created_at: str = ""


@dataclass
class ReplyOption:
    style: str
    emoji: str
    reply: str
    affection_delta: int
    risk: str = "low"  # "low" | "medium" | "high"
    reason: str = ""


@dataclass
class AnalysisResult:
    detected_her_message: str
    mood: str
    danger_level: int
    subtext: str
    options: list[ReplyOption] = field(default_factory=list)


@dataclass
class ExtractedProfile:
    personality_summary: str = ""
    communication_habits: str = ""
    effective_strategies: str = ""
    taboos: str = ""
    my_speaking_style: str = ""
    memories: list[dict[str, str]] = field(default_factory=list)


@dataclass
class AppSettings:
    provider: str = "codex"  # "codex" | "claude" | "agy" | "openai_api" | "mock"
    model: str = ""
    effort: str = "low"  # "low" | "medium" | "high"
    auto_paste: bool = True
    dock_to_wechat: bool = True
    dock_position: str = "top"  # screen top | WeChat bottom | WeChat right
    capture_mode: str = "region"  # "region" | "window"
    api_base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    api_model: str = "gpt-4o-mini"
    active_profile_id: int = 1
