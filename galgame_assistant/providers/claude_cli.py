from __future__ import annotations

import json

from ..models import AnalysisResult, ExtractedProfile
from ..prompts import PROFILE_EXTRACTION_SCHEMA, REPLY_ANALYSIS_SCHEMA
from .base import (
    BaseProvider,
    ProviderError,
    extract_json_object,
    parse_analysis_result,
    parse_extracted_profile,
    resolve_cli_command,
    run_cli_subprocess,
)


def build_claude_command(
    cli_cmd: list[str],
    model: str = "",
    has_image: bool = False,
) -> list[str]:
    cmd = [*cli_cmd, "-p", "--output-format", "json"]
    if has_image:
        cmd.extend(["--allowedTools", "Read"])
    else:
        cmd.extend(["--tools", ""])
    if model.strip():
        cmd.extend(["--model", model.strip()])
    return cmd


class ClaudeCLIProvider(BaseProvider):
    """Zero-API-key provider powered by local Claude Code CLI (`claude -p`)."""

    name = "claude"
    display_name = "Claude CLI"

    def __init__(self, model: str = "", timeout: int = 90) -> None:
        self.model = model.strip()
        self.timeout = timeout

    def _run_structured(self, prompt: str, schema: dict, image_path: str | None = None) -> dict:
        cli_cmd = resolve_cli_command("claude")
        if not cli_cmd:
            raise ProviderError("未检测到本机 claude 命令，请在设置中切换其他引擎。")

        schema_str = json.dumps(schema, ensure_ascii=False)
        image_instruction = ""
        if image_path:
            image_instruction = f"\n\n请先使用 Read 工具读取并观察本地微信聊天截图文件：{image_path}"

        full_prompt = (
            f"{prompt}{image_instruction}\n\n"
            f"请严格按以下 JSON Schema 输出纯 JSON 对象，不要包含任何多余文字或 Markdown 围栏：\n{schema_str}"
        )

        cmd = build_claude_command(cli_cmd=cli_cmd, model=self.model, has_image=bool(image_path))
        code, stdout, stderr = run_cli_subprocess(cmd, full_prompt, timeout=self.timeout)
        if code != 0 and not stdout.strip():
            detail = (stderr or stdout).strip()
            raise ProviderError(f"Claude CLI 执行失败（退出码 {code}）：{detail[:400]}")

        inner_text = stdout
        try:
            wrapper = json.loads(stdout)
            if isinstance(wrapper, dict) and "result" in wrapper:
                inner_text = str(wrapper["result"])
        except json.JSONDecodeError:
            pass

        return extract_json_object(inner_text)

    def generate_replies(self, prompt: str, image_path: str | None = None) -> AnalysisResult:
        data = self._run_structured(prompt, REPLY_ANALYSIS_SCHEMA, image_path=image_path)
        return parse_analysis_result(data)

    def extract_profile(self, prompt: str) -> ExtractedProfile:
        data = self._run_structured(prompt, PROFILE_EXTRACTION_SCHEMA, image_path=None)
        return parse_extracted_profile(data)
