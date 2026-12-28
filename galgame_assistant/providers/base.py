from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from abc import ABC, abstractmethod
from pathlib import Path

from ..models import AnalysisResult, ExtractedProfile, ReplyOption


class ProviderError(Exception):
    """Raised when an AI provider fails or returns invalid output."""


def extract_json_object(text: str) -> dict:
    """Robustly extract a JSON object from raw text, fenced blocks, or mixed stdout."""
    raw = (text or "").strip()
    if not raw:
        raise ProviderError("模型返回为空，无法解析 JSON。")

    # 1. Direct parse
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # 2. Fenced code block ```json ... ```
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        try:
            parsed = json.loads(fence_match.group(1))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    # 3. Outermost {...} substring
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        candidate = raw[start : end + 1]
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            raise ProviderError(f"JSON 解析失败：{exc}\n原始输出片段：{candidate[:240]}") from exc

    raise ProviderError(f"未在输出中找到有效 JSON 对象。\n原始输出片段：{raw[:240]}")


def parse_analysis_result(data: dict) -> AnalysisResult:
    raw_options = data.get("options")
    if not isinstance(raw_options, list) or not raw_options:
        raise ProviderError("返回 JSON 缺少有效的 options 列表。")

    options: list[ReplyOption] = []
    for item in raw_options[:4]:
        if not isinstance(item, dict):
            continue
        reply = str(item.get("reply", "")).strip()
        if not reply:
            continue
        risk = str(item.get("risk", "low")).strip().lower()
        if risk not in ("low", "medium", "high"):
            risk = "low"
        try:
            delta = int(item.get("affection_delta", 0))
        except (TypeError, ValueError):
            delta = 0
        options.append(
            ReplyOption(
                style=str(item.get("style", "推荐回复")).strip() or "推荐回复",
                emoji=str(item.get("emoji", "💬")).strip() or "💬",
                reply=reply,
                affection_delta=delta,
                risk=risk,
                reason=str(item.get("reason", "")).strip(),
            )
        )

    if not options:
        raise ProviderError("options 列表中没有可用回复内容。")

    try:
        danger = int(data.get("danger_level", 30))
    except (TypeError, ValueError):
        danger = 30
    danger = max(0, min(100, danger))

    return AnalysisResult(
        detected_her_message=str(data.get("detected_her_message", "")).strip(),
        mood=str(data.get("mood", "情绪待观察")).strip() or "情绪待观察",
        danger_level=danger,
        subtext=str(data.get("subtext", "")).strip(),
        options=options,
    )


def parse_extracted_profile(data: dict) -> ExtractedProfile:
    raw_memories = data.get("memories")
    memories: list[dict[str, str]] = []
    if isinstance(raw_memories, list):
        for item in raw_memories:
            if not isinstance(item, dict):
                continue
            content = str(item.get("content", "")).strip()
            if not content:
                continue
            memories.append(
                {
                    "category": str(item.get("category", "习惯")).strip() or "习惯",
                    "content": content,
                }
            )

    return ExtractedProfile(
        personality_summary=str(data.get("personality_summary", "")).strip(),
        communication_habits=str(data.get("communication_habits", "")).strip(),
        effective_strategies=str(data.get("effective_strategies", "")).strip(),
        taboos=str(data.get("taboos", "")).strip(),
        my_speaking_style=str(data.get("my_speaking_style", "")).strip(),
        memories=memories,
    )


def resolve_cli_command(binary_name: str) -> list[str] | None:
    """Resolve an executable path into a subprocess command list, handling Windows wrappers."""
    path = shutil.which(binary_name)
    if not path:
        return None

    p = Path(path)
    suffix = p.suffix.lower()
    if os.name == "nt":
        if suffix == ".ps1":
            for alt_ext in (".exe", ".cmd", ".bat"):
                sibling = p.with_suffix(alt_ext)
                if sibling.exists():
                    if alt_ext == ".exe":
                        return [str(sibling)]
                    return ["cmd", "/c", str(sibling)]
            ps_exe = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
            return [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(p)]
        if suffix in (".cmd", ".bat"):
            return ["cmd", "/c", str(p)]
    return [str(p)]


def run_cli_subprocess(
    cmd: list[str],
    stdin_text: str,
    timeout: int = 90,
) -> tuple[int, str, str]:
    """Run a CLI subprocess quietly with UTF-8 encoding and no flashing console window."""
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"

    kwargs: dict = {
        "input": stdin_text,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "capture_output": True,
        "timeout": timeout,
        "env": env,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    try:
        proc = subprocess.run(cmd, **kwargs)
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        raise ProviderError(f"CLI 调用超时（>{timeout}秒）。可尝试在设置里切换更轻量的模型或调低 effort。") from exc
    except OSError as exc:
        raise ProviderError(f"启动 CLI 失败：{exc}") from exc


class BaseProvider(ABC):
    name: str = "base"
    display_name: str = "Base"

    @abstractmethod
    def generate_replies(self, prompt: str, image_path: str | None = None) -> AnalysisResult:
        """Analyze current context and return Galgame reply options."""

    @abstractmethod
    def extract_profile(self, prompt: str) -> ExtractedProfile:
        """Analyze historical chat text and extract profile + memories."""
