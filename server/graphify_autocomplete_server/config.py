"""Configuration loading for the Graphify Autocomplete background server."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional


DEFAULT_INTENT_FILES: tuple[str, ...] = (
    ".graphify/TASK.md",
    ".graphify/SESSION.md",
    ".graphify/GOAL.md",
    "TASK.md",
    "SESSION.md",
    "GOAL.md",
    "FOCUS.md",
    ".graphify-task.md",
    ".graphify-session.md",
    ".graphify-goal.md",
)

DEFAULT_MODELS: dict[str, str] = {
    "gemini": "gemini-2.5-flash",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-3-5-haiku-latest",
    "mock": "mock-graphify-v1",
}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass
class ServerConfig:
    """Runtime configuration for the background autocomplete server."""

    host: str = "127.0.0.1"
    port: int = 42890
    unix_socket: Optional[str] = None
    default_workspace: Optional[str] = None
    graphify_dir: str = "graphify-out"
    intent_files: tuple[str, ...] = DEFAULT_INTENT_FILES

    # LLM provider settings
    provider: str = "gemini"
    model: Optional[str] = None
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    request_timeout_sec: float = 15.0
    temperature: float = 0.1
    default_max_tokens: int = 128

    # Prompt & retrieval budgets
    max_prefix_chars: int = 6000
    max_suffix_chars: int = 2000
    max_graph_context_chars: int = 6000
    max_intent_chars: int = 3000
    max_recent_files: int = 5

    # Cache & background watcher
    cache_max_entries: int = 256
    cache_ttl_sec: float = 120.0
    watch_interval_sec: float = 2.0
    log_level: str = "INFO"

    def resolved_model(self) -> str:
        if self.model:
            return self.model
        return DEFAULT_MODELS.get(self.provider, "gemini-2.5-flash")

    def resolved_api_key(self) -> Optional[str]:
        if self.api_key:
            return self.api_key
        if self.provider == "gemini":
            return os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if self.provider == "openai":
            return os.environ.get("OPENAI_API_KEY")
        if self.provider == "anthropic":
            return os.environ.get("ANTHROPIC_API_KEY")
        return None

    @classmethod
    def from_env(cls) -> "ServerConfig":
        provider = os.environ.get("GRAPHIFY_AUTOCOMPLETE_PROVIDER", "").strip().lower()
        if not provider:
            if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
                provider = "gemini"
            elif os.environ.get("OPENAI_API_KEY"):
                provider = "openai"
            elif os.environ.get("ANTHROPIC_API_KEY"):
                provider = "anthropic"
            else:
                provider = "gemini"

        intent_override = os.environ.get("GRAPHIFY_AUTOCOMPLETE_INTENT_FILES", "").strip()
        intent_files = (
            tuple(p.strip() for p in intent_override.split(",") if p.strip())
            if intent_override
            else DEFAULT_INTENT_FILES
        )

        return cls(
            host=os.environ.get("GRAPHIFY_AUTOCOMPLETE_HOST", "127.0.0.1"),
            port=_env_int("GRAPHIFY_AUTOCOMPLETE_PORT", 42890),
            unix_socket=os.environ.get("GRAPHIFY_AUTOCOMPLETE_SOCKET") or None,
            default_workspace=os.environ.get("GRAPHIFY_AUTOCOMPLETE_WORKSPACE") or None,
            graphify_dir=os.environ.get("GRAPHIFY_AUTOCOMPLETE_GRAPHIFY_DIR", "graphify-out"),
            intent_files=intent_files,
            provider=provider,
            model=os.environ.get("GRAPHIFY_AUTOCOMPLETE_MODEL") or None,
            api_key=os.environ.get("GRAPHIFY_AUTOCOMPLETE_API_KEY") or None,
            base_url=os.environ.get("GRAPHIFY_AUTOCOMPLETE_BASE_URL") or None,
            request_timeout_sec=_env_float("GRAPHIFY_AUTOCOMPLETE_TIMEOUT", 15.0),
            temperature=_env_float("GRAPHIFY_AUTOCOMPLETE_TEMPERATURE", 0.1),
            default_max_tokens=_env_int("GRAPHIFY_AUTOCOMPLETE_MAX_TOKENS", 128),
            max_prefix_chars=_env_int("GRAPHIFY_AUTOCOMPLETE_MAX_PREFIX_CHARS", 6000),
            max_suffix_chars=_env_int("GRAPHIFY_AUTOCOMPLETE_MAX_SUFFIX_CHARS", 2000),
            max_graph_context_chars=_env_int("GRAPHIFY_AUTOCOMPLETE_MAX_GRAPH_CHARS", 6000),
            max_intent_chars=_env_int("GRAPHIFY_AUTOCOMPLETE_MAX_INTENT_CHARS", 3000),
            cache_max_entries=_env_int("GRAPHIFY_AUTOCOMPLETE_CACHE_SIZE", 256),
            cache_ttl_sec=_env_float("GRAPHIFY_AUTOCOMPLETE_CACHE_TTL", 120.0),
            watch_interval_sec=_env_float("GRAPHIFY_AUTOCOMPLETE_WATCH_INTERVAL", 2.0),
            log_level=os.environ.get("GRAPHIFY_AUTOCOMPLETE_LOG_LEVEL", "INFO").upper(),
        )


def load_workspace_overrides(workspace_root: Path) -> dict[str, Any]:
    """Load optional per-workspace `.graphify-autocomplete.json` settings."""
    cfg_path = workspace_root / ".graphify-autocomplete.json"
    if not cfg_path.is_file():
        return {}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}
