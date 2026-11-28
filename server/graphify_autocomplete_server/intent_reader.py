"""Reader for developer task/goal/session context files (`TASK.md`, `GOAL.md`, `SESSION.md`, etc.)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .config import DEFAULT_INTENT_FILES
from .graphify_reader import tokenize_identifiers


_TICKET_RE = re.compile(r"\b([A-Z]{2,10}-\d{1,7}|#\d{1,7})\b")
_BACKTICK_RE = re.compile(r"`([^`\n]{2,120})`")
_FILE_PATH_RE = re.compile(r"\b([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+\.[A-Za-z0-9]{1,10})\b")

_STOP_WORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "into",
        "when",
        "where",
        "what",
        "which",
        "should",
        "must",
        "need",
        "needs",
        "work",
        "right",
        "now",
        "have",
        "has",
        "are",
        "was",
        "were",
        "will",
        "would",
        "could",
        "about",
        "todo",
        "task",
        "goal",
        "session",
        "description",
        "acceptance",
        "criteria",
        "notes",
        "ticket",
        "jira",
        "make",
        "sure",
        "using",
        "used",
        "also",
        "than",
        "then",
    }
)


@dataclass
class IntentContext:
    """Parsed developer intent / active work context."""

    found: bool
    file_path: Optional[str] = None
    raw_text: str = ""
    rendered_text: str = ""
    ticket_ids: tuple[str, ...] = ()
    mentioned_files: tuple[str, ...] = ()
    mentioned_symbols: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    mtime_ns: int = 0


class IntentReader:
    """Discovers and caches the active task/goal/session markdown document."""

    def __init__(
        self,
        workspace_root: Path,
        candidate_files: tuple[str, ...] = DEFAULT_INTENT_FILES,
        max_chars: int = 3000,
    ) -> None:
        self.workspace_root = workspace_root.resolve()
        self.candidate_files = candidate_files
        self.max_chars = max_chars
        self._cached: Optional[IntentContext] = None

    def resolve_active_file(self, explicit_path: Optional[str] = None) -> Optional[Path]:
        if explicit_path:
            p = Path(explicit_path)
            if not p.is_absolute():
                p = self.workspace_root / p
            if p.is_file():
                return p
        for rel in self.candidate_files:
            candidate = self.workspace_root / rel
            if candidate.is_file():
                return candidate
        return None

    def has_changed(self, explicit_path: Optional[str] = None) -> bool:
        active = self.resolve_active_file(explicit_path)
        if active is None:
            return self._cached is not None and self._cached.found
        try:
            mtime_ns = active.stat().st_mtime_ns
            rel = active.resolve().relative_to(self.workspace_root).as_posix()
        except (OSError, ValueError):
            return True
        if self._cached is None or not self._cached.found:
            return True
        return self._cached.file_path != rel or self._cached.mtime_ns != mtime_ns

    def load(
        self,
        explicit_path: Optional[str] = None,
        force: bool = False,
    ) -> IntentContext:
        active = self.resolve_active_file(explicit_path)
        if active is None:
            self._cached = IntentContext(found=False)
            return self._cached

        try:
            st = active.stat()
            mtime_ns = st.st_mtime_ns
        except OSError:
            self._cached = IntentContext(found=False)
            return self._cached

        try:
            rel_path = active.resolve().relative_to(self.workspace_root).as_posix()
        except ValueError:
            rel_path = str(active)

        if (
            not force
            and self._cached is not None
            and self._cached.found
            and self._cached.file_path == rel_path
            and self._cached.mtime_ns == mtime_ns
        ):
            return self._cached

        try:
            raw_text = active.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            self._cached = IntentContext(found=False)
            return self._cached

        if not raw_text:
            self._cached = IntentContext(
                found=True,
                file_path=rel_path,
                raw_text="",
                rendered_text="",
                mtime_ns=mtime_ns,
            )
            return self._cached

        tickets = tuple(dict.fromkeys(_TICKET_RE.findall(raw_text)))
        mentioned_files = tuple(dict.fromkeys(_FILE_PATH_RE.findall(raw_text)))
        mentioned_symbols = tuple(
            dict.fromkeys(
                s.strip()
                for s in _BACKTICK_RE.findall(raw_text)
                if "/" not in s and " " not in s.strip()
            )
        )

        # Extract informative tokens for graph retrieval
        raw_tokens = tokenize_identifiers(
            " ".join(mentioned_symbols) + " " + " ".join(mentioned_files) + " " + raw_text
        )
        keywords = tuple(
            tok for tok in raw_tokens if len(tok) >= 3 and tok not in _STOP_WORDS
        )[:40]

        rendered = raw_text
        if len(rendered) > self.max_chars:
            rendered = rendered[: self.max_chars - 20].rstrip() + "\n... [truncated]"

        self._cached = IntentContext(
            found=True,
            file_path=rel_path,
            raw_text=raw_text,
            rendered_text=rendered,
            ticket_ids=tickets,
            mentioned_files=mentioned_files,
            mentioned_symbols=mentioned_symbols,
            keywords=keywords,
            mtime_ns=mtime_ns,
        )
        return self._cached
