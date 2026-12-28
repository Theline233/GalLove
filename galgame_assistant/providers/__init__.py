from __future__ import annotations

from ..models import AppSettings
from .agy_cli import AgyCLIProvider
from .base import BaseProvider, ProviderError, resolve_cli_command
from .claude_cli import ClaudeCLIProvider
from .codex_cli import CodexCLIProvider
from .mock_provider import MockProvider
from .openai_api import OpenAIAPIProvider


def detect_available_clis() -> dict[str, str | None]:
    """Detect locally installed AI CLI tools."""
    results: dict[str, str | None] = {}
    for name in ("codex", "claude", "agy"):
        cmd = resolve_cli_command(name)
        results[name] = cmd[-1] if cmd else None
    return results


def pick_default_provider() -> str:
    clis = detect_available_clis()
    if clis.get("codex"):
        return "codex"
    if clis.get("claude"):
        return "claude"
    if clis.get("agy"):
        return "agy"
    return "mock"


def create_provider(settings: AppSettings) -> BaseProvider:
    choice = (settings.provider or "codex").strip().lower()
    if choice == "codex":
        return CodexCLIProvider(model=settings.model, effort=settings.effort)
    if choice == "claude":
        return ClaudeCLIProvider(model=settings.model)
    if choice == "agy":
        return AgyCLIProvider(model=settings.model)
    if choice == "openai_api":
        return OpenAIAPIProvider(
            base_url=settings.api_base_url,
            api_key=settings.api_key,
            model=settings.api_model,
        )
    return MockProvider()


__all__ = [
    "AgyCLIProvider",
    "BaseProvider",
    "ClaudeCLIProvider",
    "CodexCLIProvider",
    "MockProvider",
    "OpenAIAPIProvider",
    "ProviderError",
    "create_provider",
    "detect_available_clis",
    "pick_default_provider",
]
