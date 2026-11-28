"""F18 — Provider interface + Ollama (local) + Gemini (hosted) + factory.
F16 — one retry on invalid JSON, then the caller falls back to a
deterministic-only review.
"""
from __future__ import annotations

import json
import os

import httpx
from pydantic import ValidationError

from ..errors import SentryError
from ..netutil import sanitize_proxy_env
from .mock_provider import MockProvider
from .prompts import (DIAGNOSIS_SYSTEM, SYSTEM_PROMPT, ReviewContext,
                      build_diagnosis_prompt, build_user_prompt)
from .schema import ReviewResult


class LLMUnavailable(SentryError):
    """The provider failed or returned invalid output twice. Caller falls back."""


class OllamaProvider:
    """Local model via Ollama. Default model qwen3:1.7b (env OLLAMA_MODEL)."""

    name = "ollama"

    def __init__(self):
        self.host = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
        self.model = os.environ.get("OLLAMA_MODEL", "qwen3:1.7b")

    def _chat(self, system: str, user: str, json_mode: bool) -> tuple[str, int]:
        sanitize_proxy_env()
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "stream": False,
            "options": {"temperature": 0.1},
        }
        if json_mode:
            payload["format"] = "json"
        resp = httpx.post(f"{self.host}/api/chat", json=payload, timeout=300.0)
        resp.raise_for_status()
        data = resp.json()
        tokens = int(data.get("prompt_eval_count", 0)) + int(data.get("eval_count", 0))
        return data["message"]["content"], tokens

    def review(self, ctx: ReviewContext) -> tuple[ReviewResult, int]:
        content, tokens = self._chat(SYSTEM_PROMPT, build_user_prompt(ctx), json_mode=True)
        return ReviewResult.model_validate(json.loads(content)), tokens

    def diagnose(self, ctx: ReviewContext, tests: dict) -> tuple[str, int]:
        content, tokens = self._chat(DIAGNOSIS_SYSTEM, build_diagnosis_prompt(ctx, tests),
                                     json_mode=False)
        return content.strip(), tokens

    def reachable(self) -> bool:
        try:
            resp = httpx.get(f"{self.host}/api/tags", timeout=5.0)
            return resp.status_code == 200
        except Exception:
            return False


class GeminiProvider:
    """Hosted Gemini — only constructed when GEMINI_API_KEY is present."""

    name = "gemini"

    def __init__(self):
        self.key = os.environ.get("GEMINI_API_KEY", "")
        self.model = os.environ.get("GEMINI_MODEL", "gemini-2.0-flash")

    def _chat(self, system: str, user: str, json_mode: bool) -> tuple[str, int]:
        sanitize_proxy_env()
        url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
               f"{self.model}:generateContent?key={self.key}")
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0.1},
        }
        if json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"
        resp = httpx.post(url, json=body, timeout=120.0)
        resp.raise_for_status()
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        usage = data.get("usageMetadata", {})
        tokens = int(usage.get("totalTokenCount", 0))
        return text, tokens

    def review(self, ctx: ReviewContext) -> tuple[ReviewResult, int]:
        content, tokens = self._chat(SYSTEM_PROMPT, build_user_prompt(ctx), json_mode=True)
        return ReviewResult.model_validate(json.loads(content)), tokens

    def diagnose(self, ctx: ReviewContext, tests: dict) -> tuple[str, int]:
        content, tokens = self._chat(DIAGNOSIS_SYSTEM, build_diagnosis_prompt(ctx, tests),
                                     json_mode=False)
        return content.strip(), tokens


def make_provider(name: str):
    name = (name or "mock").lower()
    if name == "ollama":
        return OllamaProvider()
    if name == "gemini":
        if not os.environ.get("GEMINI_API_KEY"):
            raise LLMUnavailable("GEMINI_API_KEY is not set; cannot use the gemini provider")
        return GeminiProvider()
    return MockProvider()


def review_with_retry(provider, ctx: ReviewContext) -> tuple[ReviewResult, int]:
    """F16: validate with pydantic; one retry on invalid JSON/output;
    then raise LLMUnavailable so the controller uses the deterministic fallback."""
    last_exc: Exception | None = None
    total_tokens = 0
    for _attempt in range(2):
        try:
            result, tokens = provider.review(ctx)
            total_tokens += tokens
            return result, total_tokens
        except (ValidationError, json.JSONDecodeError, ValueError, KeyError,
                httpx.HTTPError) as exc:
            last_exc = exc
            continue
    raise LLMUnavailable(f"provider '{getattr(provider, 'name', '?')}' failed twice: {last_exc}")
