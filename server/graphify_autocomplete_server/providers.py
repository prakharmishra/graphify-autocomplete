"""LLM provider adapters using Python standard library `urllib.request`."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Optional, Protocol

from .config import ServerConfig


class ProviderError(RuntimeError):
    """Raised when an upstream LLM provider fails or is misconfigured."""


@dataclass
class CompletionResult:
    text: str
    provider: str
    model: str


class LLMProvider(Protocol):
    name: str
    model: str

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        temperature: float,
    ) -> CompletionResult: ...


def _post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout_sec: float,
) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise ProviderError(f"HTTP {exc.code} from {url}: {err_body[:400]}") from exc
    except urllib.error.URLError as exc:
        raise ProviderError(f"Network error contacting {url}: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise ProviderError(f"Invalid JSON response from {url}: {exc}") from exc


class GeminiProvider:
    """Google Gemini API provider via REST `generateContent`."""

    name = "gemini"

    def __init__(
        self,
        api_key: Optional[str],
        model: str = "gemini-2.5-flash",
        base_url: Optional[str] = None,
        timeout_sec: float = 15.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = (base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        self.timeout_sec = timeout_sec

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        temperature: float,
    ) -> CompletionResult:
        if not self.api_key:
            raise ProviderError("GEMINI_API_KEY (or GOOGLE_API_KEY) is not set.")
        model_path = urllib.parse.quote(self.model, safe="")
        url = f"{self.base_url}/models/{model_path}:generateContent?key={urllib.parse.quote(self.api_key, safe='')}"
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            },
        }
        data = _post_json(url, payload, headers={}, timeout_sec=self.timeout_sec)
        candidates = data.get("candidates") or []
        if not candidates:
            return CompletionResult(text="", provider=self.name, model=self.model)
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
        return CompletionResult(text=text, provider=self.name, model=self.model)


class OpenAIProvider:
    """OpenAI and OpenAI-compatible APIs (Ollama, vLLM, LM Studio, OpenRouter, Groq)."""

    name = "openai"

    def __init__(
        self,
        api_key: Optional[str],
        model: str = "gpt-4o-mini",
        base_url: Optional[str] = None,
        timeout_sec: float = 15.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")
        self.timeout_sec = timeout_sec

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        temperature: float,
    ) -> CompletionResult:
        headers: dict[str, str] = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        elif "api.openai.com" in self.base_url:
            raise ProviderError("OPENAI_API_KEY is not set.")

        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        data = _post_json(url, payload, headers=headers, timeout_sec=self.timeout_sec)
        choices = data.get("choices") or []
        if not choices:
            return CompletionResult(text="", provider=self.name, model=self.model)
        msg = choices[0].get("message") or {}
        text = str(msg.get("content") or "")
        return CompletionResult(text=text, provider=self.name, model=self.model)


class AnthropicProvider:
    """Anthropic Messages API provider."""

    name = "anthropic"

    def __init__(
        self,
        api_key: Optional[str],
        model: str = "claude-3-5-haiku-latest",
        base_url: Optional[str] = None,
        timeout_sec: float = 15.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = (base_url or "https://api.anthropic.com/v1").rstrip("/")
        self.timeout_sec = timeout_sec

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        temperature: float,
    ) -> CompletionResult:
        if not self.api_key:
            raise ProviderError("ANTHROPIC_API_KEY is not set.")
        url = f"{self.base_url}/messages"
        payload = {
            "model": self.model,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }
        data = _post_json(url, payload, headers=headers, timeout_sec=self.timeout_sec)
        content = data.get("content") or []
        text = "".join(
            str(block.get("text") or "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        )
        return CompletionResult(text=text, provider=self.name, model=self.model)


class MockProvider:
    """Deterministic offline provider for local testing and integration checks."""

    name = "mock"

    def __init__(self, model: str = "mock-graphify-v1") -> None:
        self.model = model

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        temperature: float,
    ) -> CompletionResult:
        # Synthesize a deterministic, context-aware completion from prompt hints
        hint = "pass"
        for line in user_prompt.splitlines():
            if line.startswith("- `") and "(" in line:
                sym = line.split("`")[1]
                if sym:
                    hint = f"{sym}()"
                    break
        if "def " in user_prompt.splitlines()[-6:]:
            text = f"    return {hint}"
        else:
            text = hint
        return CompletionResult(text=text, provider=self.name, model=self.model)


def create_provider(config: ServerConfig) -> LLMProvider:
    provider = config.provider.lower().strip()
    model = config.resolved_model()
    api_key = config.resolved_api_key()
    if provider == "gemini":
        return GeminiProvider(
            api_key=api_key,
            model=model,
            base_url=config.base_url,
            timeout_sec=config.request_timeout_sec,
        )
    if provider == "openai":
        return OpenAIProvider(
            api_key=api_key,
            model=model,
            base_url=config.base_url,
            timeout_sec=config.request_timeout_sec,
        )
    if provider == "anthropic":
        return AnthropicProvider(
            api_key=api_key,
            model=model,
            base_url=config.base_url,
            timeout_sec=config.request_timeout_sec,
        )
    if provider == "mock":
        return MockProvider(model=model)
    raise ProviderError(f"Unsupported provider: {config.provider!r}")
