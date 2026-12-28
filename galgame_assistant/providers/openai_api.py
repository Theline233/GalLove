from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from pathlib import Path

from ..models import AnalysisResult, ExtractedProfile
from ..prompts import PROFILE_EXTRACTION_SCHEMA, REPLY_ANALYSIS_SCHEMA
from .base import (
    BaseProvider,
    ProviderError,
    extract_json_object,
    parse_analysis_result,
    parse_extracted_profile,
)


class OpenAIAPIProvider(BaseProvider):
    """Optional OpenAI-compatible HTTP provider (pure stdlib urllib)."""

    name = "openai_api"
    display_name = "OpenAI API"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str = "gpt-4o-mini",
        timeout: int = 60,
    ) -> None:
        self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")
        self.api_key = (api_key or "").strip()
        self.model = (model or "gpt-4o-mini").strip()
        self.timeout = timeout

    def _call_chat(self, prompt: str, schema: dict, image_path: str | None = None) -> dict:
        if not self.api_key:
            raise ProviderError("OpenAI 兼容 API 模式需要填写 API Key，或改用免 Key 的 Codex / Claude CLI。")

        schema_str = json.dumps(schema, ensure_ascii=False)
        text_content = f"{prompt}\n\n请严格按以下 JSON Schema 返回纯 JSON 对象：\n{schema_str}"

        if image_path and Path(image_path).exists():
            b64 = base64.b64encode(Path(image_path).read_bytes()).decode("ascii")
            user_content: str | list[dict] = [
                {"type": "text", "text": text_content},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{b64}"},
                },
            ]
        else:
            user_content = text_content

        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": "你是一个只输出严格合法 JSON 的恋爱聊天辅助助手。"},
                {"role": "user", "content": user_content},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.7,
        }

        url = f"{self.base_url}/chat/completions"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise ProviderError(f"API 请求失败（HTTP {exc.code}）：{err_body[:300]}") from exc
        except urllib.error.URLError as exc:
            raise ProviderError(f"API 网络错误：{exc.reason}") from exc

        try:
            resp_json = json.loads(body)
            content = resp_json["choices"][0]["message"]["content"]
        except (KeyError, IndexError, json.JSONDecodeError) as exc:
            raise ProviderError(f"API 响应结构异常：{body[:300]}") from exc

        return extract_json_object(str(content))

    def generate_replies(self, prompt: str, image_path: str | None = None) -> AnalysisResult:
        data = self._call_chat(prompt, REPLY_ANALYSIS_SCHEMA, image_path=image_path)
        return parse_analysis_result(data)

    def extract_profile(self, prompt: str) -> ExtractedProfile:
        data = self._call_chat(prompt, PROFILE_EXTRACTION_SCHEMA, image_path=None)
        return parse_extracted_profile(data)
