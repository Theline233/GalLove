from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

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


def build_codex_command(
    cli_cmd: list[str],
    schema_path: str,
    output_path: str,
    effort: str = "low",
    model: str = "",
    image_path: str | None = None,
) -> list[str]:
    cmd = [
        *cli_cmd,
        "exec",
        "--skip-git-repo-check",
        "--ephemeral",
        "--no-read-memories",
        "--no-subagents",
        "--web-search",
        "disabled",
        "--color",
        "never",
        "-s",
        "read-only",
        "--effort",
        effort or "low",
        "--output-schema",
        schema_path,
        "-o",
        output_path,
    ]
    if model.strip():
        cmd.extend(["-m", model.strip()])
    if image_path:
        cmd.extend(["-i", str(image_path)])
    cmd.append("-")
    return cmd


class CodexCLIProvider(BaseProvider):
    """Zero-API-key provider powered by local OpenAI Codex CLI (`codex exec`)."""

    name = "codex"
    display_name = "Codex CLI"

    def __init__(self, model: str = "", effort: str = "low", timeout: int = 90) -> None:
        self.model = model.strip()
        self.effort = effort if effort in ("low", "medium", "high") else "low"
        self.timeout = timeout

    def _run_structured(self, prompt: str, schema: dict, image_path: str | None = None) -> dict:
        cli_cmd = resolve_cli_command("codex")
        if not cli_cmd:
            raise ProviderError("未检测到本机 codex 命令，请先安装或登录 Codex CLI，或在设置中切换其他引擎。")

        schema_fd, schema_file = tempfile.mkstemp(prefix="gallove_schema_", suffix=".json")
        out_fd, out_file = tempfile.mkstemp(prefix="gallove_out_", suffix=".json")
        os.close(schema_fd)
        os.close(out_fd)

        try:
            Path(schema_file).write_text(json.dumps(schema, ensure_ascii=False), encoding="utf-8")
            cmd = build_codex_command(
                cli_cmd=cli_cmd,
                schema_path=schema_file,
                output_path=out_file,
                effort=self.effort,
                model=self.model,
                image_path=image_path,
            )
            code, stdout, stderr = run_cli_subprocess(cmd, prompt, timeout=self.timeout)

            out_text = ""
            out_path = Path(out_file)
            if out_path.exists():
                out_text = out_path.read_text(encoding="utf-8", errors="replace").strip()

            if code != 0 and not out_text:
                detail = (stderr or stdout).strip()
                raise ProviderError(f"Codex CLI 执行失败（退出码 {code}）：{detail[:400]}")

            payload_text = out_text or stdout
            return extract_json_object(payload_text)
        finally:
            for temp_path in (schema_file, out_file):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass

    def generate_replies(self, prompt: str, image_path: str | None = None) -> AnalysisResult:
        data = self._run_structured(prompt, REPLY_ANALYSIS_SCHEMA, image_path=image_path)
        return parse_analysis_result(data)

    def extract_profile(self, prompt: str) -> ExtractedProfile:
        data = self._run_structured(prompt, PROFILE_EXTRACTION_SCHEMA, image_path=None)
        return parse_extracted_profile(data)
