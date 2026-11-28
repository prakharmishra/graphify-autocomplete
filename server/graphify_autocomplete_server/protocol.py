"""IDE-agnostic JSON protocol schemas for Graphify Autocomplete."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class CursorPosition:
    """1-based line and 0-based column cursor location."""

    line: int = 1
    col: int = 0


@dataclass
class CompletionRequest:
    """Payload sent by any IDE client requesting an inline completion."""

    workspace_root: str
    file_path: str
    prefix: str
    suffix: str = ""
    language: str = ""
    cursor: CursorPosition = field(default_factory=CursorPosition)
    trigger: str = "auto"  # "auto" | "manual"
    max_tokens: Optional[int] = None
    multiline: bool = True
    request_id: str = ""
    intent_file: Optional[str] = None
    client_name: str = "unknown"

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CompletionRequest":
        cursor_raw = payload.get("cursor") or {}
        cursor = CursorPosition(
            line=int(cursor_raw.get("line", 1)),
            col=int(cursor_raw.get("col", 0)),
        )
        max_tokens_raw = payload.get("max_tokens")
        return cls(
            workspace_root=str(payload.get("workspace_root") or ""),
            file_path=str(payload.get("file_path") or ""),
            prefix=str(payload.get("prefix") or ""),
            suffix=str(payload.get("suffix") or ""),
            language=str(payload.get("language") or ""),
            cursor=cursor,
            trigger=str(payload.get("trigger") or "auto"),
            max_tokens=int(max_tokens_raw) if max_tokens_raw is not None else None,
            multiline=bool(payload.get("multiline", True)),
            request_id=str(payload.get("request_id") or ""),
            intent_file=payload.get("intent_file") or None,
            client_name=str(payload.get("client_name") or "unknown"),
        )


@dataclass
class IDEEvent:
    """Lifecycle event pushed by an IDE client to the background agent."""

    event: str
    workspace_root: str
    file_path: str = ""
    language: str = ""
    client_name: str = "unknown"
    data: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "IDEEvent":
        data = payload.get("data")
        return cls(
            event=str(payload.get("event") or ""),
            workspace_root=str(payload.get("workspace_root") or ""),
            file_path=str(payload.get("file_path") or ""),
            language=str(payload.get("language") or ""),
            client_name=str(payload.get("client_name") or "unknown"),
            data=data if isinstance(data, dict) else {},
        )
