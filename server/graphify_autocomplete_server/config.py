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


@dataclass(frozen=True)
class RelatedRoot:
    """Another repository whose Graphify graph belongs to the same project."""

    label: str
    path: Path
    graphify_dir: str


@dataclass
class ServerConfig:
    """Runtime configuration for the background autocomplete server."""

    host: str = "127.0.0.1"
    port: int = 42890
    unix_socket: Optional[str] = None
    default_workspace: Optional[str] = None
    graphify_dir: str = "graphify-out"
    intent_files: tuple[str, ...] = DEFAULT_INTENT_FILES
    related_roots_env: tuple[str, ...] = ()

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
    max_related_graph_chars: int = 2500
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
        related_env = os.environ.get("GRAPHIFY_AUTOCOMPLETE_RELATED_ROOTS", "")
        related_roots_env = tuple(p.strip() for p in related_env.split(",") if p.strip())

        return cls(
            host=os.environ.get("GRAPHIFY_AUTOCOMPLETE_HOST", "127.0.0.1"),
            port=_env_int("GRAPHIFY_AUTOCOMPLETE_PORT", 42890),
            unix_socket=os.environ.get("GRAPHIFY_AUTOCOMPLETE_SOCKET") or None,
            default_workspace=os.environ.get("GRAPHIFY_AUTOCOMPLETE_WORKSPACE") or None,
            graphify_dir=os.environ.get("GRAPHIFY_AUTOCOMPLETE_GRAPHIFY_DIR", "graphify-out"),
            intent_files=intent_files,
            related_roots_env=related_roots_env,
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
            max_related_graph_chars=_env_int("GRAPHIFY_AUTOCOMPLETE_MAX_RELATED_CHARS", 2500),
            max_intent_chars=_env_int("GRAPHIFY_AUTOCOMPLETE_MAX_INTENT_CHARS", 3000),
            cache_max_entries=_env_int("GRAPHIFY_AUTOCOMPLETE_CACHE_SIZE", 256),
            cache_ttl_sec=_env_float("GRAPHIFY_AUTOCOMPLETE_CACHE_TTL", 120.0),
            watch_interval_sec=_env_float("GRAPHIFY_AUTOCOMPLETE_WATCH_INTERVAL", 2.0),
            log_level=os.environ.get("GRAPHIFY_AUTOCOMPLETE_LOG_LEVEL", "INFO").upper(),
        )


_SHARED_CONFIG_NAME = ".graphify-autocomplete.json"
_LOCAL_CONFIG_NAME = ".graphify-autocomplete.local.json"


def _read_json_object(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def load_workspace_overrides(workspace_root: Path) -> dict[str, Any]:
    """Load per-workspace autocomplete settings.

    `.graphify-autocomplete.json` holds shared settings. An untracked
    `.graphify-autocomplete.local.json` overrides those keys, except
    `related_roots`, which are concatenated with the shared list first.
    """
    shared = _read_json_object(workspace_root / _SHARED_CONFIG_NAME)
    local = _read_json_object(workspace_root / _LOCAL_CONFIG_NAME)
    merged = dict(shared)
    for key, value in local.items():
        if key == "related_roots":
            continue
        merged[key] = value

    roots: list[Any] = []
    shared_roots = shared.get("related_roots")
    local_roots = local.get("related_roots")
    if isinstance(shared_roots, list):
        roots.extend(shared_roots)
    if isinstance(local_roots, list):
        roots.extend(local_roots)
    if roots or "related_roots" in shared or "related_roots" in local:
        merged["related_roots"] = roots
    return merged


def _coerce_related_root(
    entry: Any,
    workspace_root: Path,
    default_graphify_dir: str,
) -> Optional[RelatedRoot]:
    name: Optional[str] = None
    graphify_dir = default_graphify_dir
    if isinstance(entry, str):
        raw_path = entry.strip()
    elif isinstance(entry, dict):
        raw_path = str(entry.get("path") or "").strip()
        explicit_name = str(entry.get("name") or "").strip()
        name = explicit_name or None
        graphify_dir = str(entry.get("graphify_dir") or default_graphify_dir).strip() or default_graphify_dir
    else:
        return None
    if not raw_path:
        return None
    path = Path(raw_path).expanduser()
    if not path.is_absolute():
        path = workspace_root / path
    try:
        path = path.resolve()
    except OSError:
        return None
    label = name or path.name or str(path)
    return RelatedRoot(label=label, path=path, graphify_dir=graphify_dir)


def resolve_related_roots(
    workspace_root: Path,
    overrides: dict[str, Any],
    extra_paths: tuple[str, ...] = (),
    default_graphify_dir: str = "graphify-out",
) -> list[RelatedRoot]:
    """Resolve shared, local, and env related roots against `workspace_root`.

    Relative paths are resolved from the open workspace. The open workspace
    itself and duplicate resolved paths are skipped. The first entry wins.
    """
    workspace_root = workspace_root.resolve()
    fallback_dir = str(overrides.get("graphify_dir") or default_graphify_dir)
    entries: list[Any] = []
    raw_roots = overrides.get("related_roots")
    if isinstance(raw_roots, list):
        entries.extend(raw_roots)
    entries.extend(extra_paths)

    resolved: list[RelatedRoot] = []
    seen: set[Path] = set()
    for entry in entries:
        root = _coerce_related_root(entry, workspace_root, fallback_dir)
        if root is None:
            continue
        if root.path == workspace_root or root.path in seen:
            continue
        seen.add(root.path)
        resolved.append(root)
    return resolved
