"""Prompt construction and completion post-processing for inline IDE autocomplete."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional

from .graph_query import RetrievedGraphContext
from .intent_reader import IntentContext
from .protocol import CompletionRequest


_FENCE_OPEN_RE = re.compile(r"^```[A-Za-z0-9_+-]*\s*\n?")
_FENCE_CLOSE_RE = re.compile(r"\n?```\s*$")

SYSTEM_PROMPT = """You are an ultra-fast, high-precision inline code autocomplete engine (Fill-in-the-Middle).
You have access to:
1. Structural codebase context retrieved from Graphify (`graph.json`, `GRAPH_REPORT.md`, and `wiki/` docs).
2. The developer's active task / session context (`TASK.md`, `GOAL.md`, or `SESSION.md`, e.g., JIRA ticket or implementation notes).
3. The current file prefix and suffix around `<CURSOR>`.

Rules:
- Output ONLY the exact code/text to insert at `<CURSOR>`.
- Do NOT wrap the output in markdown fences (no ```), do NOT explain, and do NOT repeat code already present immediately before or after `<CURSOR>`.
- Follow the exact indentation, naming conventions, imports, and APIs shown in the Graphify context and surrounding file.
- When the cursor is inside a type or request, follow field names and types from a matching symbol in a related project graph.
- Align suggestions with the developer's active task/goal when relevant to the current cursor location.
- If the cursor is in a comment or docstring, complete it naturally; otherwise emit valid code only.
- Keep completions concise and idiomatic (prefer completing the current statement, block, or function cleanly)."""


@dataclass
class BuiltPrompt:
    system_prompt: str
    user_prompt: str


def trim_prefix(prefix: str, max_chars: int) -> str:
    if len(prefix) <= max_chars:
        return prefix
    trimmed = prefix[-max_chars:]
    nl = trimmed.find("\n")
    if nl != -1 and nl < len(trimmed) - 1:
        trimmed = trimmed[nl + 1 :]
    return "... [earlier lines omitted]\n" + trimmed


def trim_suffix(suffix: str, max_chars: int) -> str:
    if len(suffix) <= max_chars:
        return suffix
    trimmed = suffix[:max_chars]
    nl = trimmed.rfind("\n")
    if nl > 0:
        trimmed = trimmed[:nl]
    return trimmed + "\n... [later lines omitted]"


def build_prompt(
    req: CompletionRequest,
    graph_ctx: RetrievedGraphContext,
    intent_ctx: IntentContext,
    recent_files: Iterable[str] = (),
    max_prefix_chars: int = 6000,
    max_suffix_chars: int = 2000,
    related_ctx: Optional[RetrievedGraphContext] = None,
) -> BuiltPrompt:
    sections: list[str] = []

    if intent_ctx.found and intent_ctx.rendered_text:
        header = f"## Active Developer Task / Focus (`{intent_ctx.file_path}`)"
        if intent_ctx.ticket_ids:
            header += f" [Tickets: {', '.join(intent_ctx.ticket_ids)}]"
        sections.append(f"{header}\n{intent_ctx.rendered_text}")

    if graph_ctx.rendered_text:
        sections.append(f"## Graphify Codebase Context\n{graph_ctx.rendered_text}")

    if related_ctx is not None and related_ctx.rendered_text:
        sections.append(f"## Related Project Graphs\n{related_ctx.rendered_text}")

    recent_list = [f for f in recent_files if f and f != req.file_path]
    if recent_list:
        sections.append("## Recently Focused Files\n" + "\n".join(f"- `{f}`" for f in recent_list))

    prefix_part = trim_prefix(req.prefix, max_prefix_chars)
    suffix_part = trim_suffix(req.suffix, max_suffix_chars)
    lang_label = req.language or "auto"
    mode_hint = "single-line or short multi-line" if req.multiline else "single-line only (no newlines)"

    sections.append(
        f"## Current Editor Buffer\n"
        f"- File: `{req.file_path}`\n"
        f"- Language: `{lang_label}`\n"
        f"- Cursor: line {req.cursor.line}, col {req.cursor.col}\n"
        f"- Mode: {mode_hint}\n\n"
        f"### Prefix (before `<CURSOR>`)\n"
        f"```{lang_label}\n{prefix_part}<CURSOR>\n```\n\n"
        f"### Suffix (after `<CURSOR>`)\n"
        f"```{lang_label}\n{suffix_part}\n```\n\n"
        f"Emit ONLY the raw insertion text for `<CURSOR>`:"
    )

    return BuiltPrompt(
        system_prompt=SYSTEM_PROMPT,
        user_prompt="\n\n".join(sections),
    )


def clean_completion(raw_text: str, prefix: str, suffix: str, multiline: bool = True) -> str:
    """Clean LLM output for direct insertion at the cursor."""
    text = (raw_text or "").replace("\r\n", "\n")
    if not text.strip():
        return ""

    # Strip accidental markdown code fences
    if text.lstrip().startswith("```"):
        text = _FENCE_OPEN_RE.sub("", text.lstrip(), count=1)
        text = _FENCE_CLOSE_RE.sub("", text, count=1)

    # Remove leading `<CURSOR>` marker if echoed by the model
    if text.startswith("<CURSOR>"):
        text = text[len("<CURSOR>") :]

    # Deduplicate overlap with the tail of prefix (e.g. model repeated current line prefix)
    current_line_prefix = prefix.rsplit("\n", 1)[-1]
    if current_line_prefix and text.startswith(current_line_prefix):
        text = text[len(current_line_prefix) :]
    else:
        # Check smaller trailing overlap on the current line
        max_overlap = min(len(current_line_prefix), len(text))
        for k in range(max_overlap, 2, -1):
            if current_line_prefix.endswith(text[:k]):
                text = text[k:]
                break

    # Deduplicate overlap with the beginning of suffix
    next_line_suffix = suffix.split("\n", 1)[0]
    if next_line_suffix and text.endswith(next_line_suffix):
        text = text[: -len(next_line_suffix)]

    if not multiline and "\n" in text:
        text = text.split("\n", 1)[0]

    # Strip trailing whitespace-only lines
    text = text.rstrip("\n")
    if not text.strip():
        return ""
    return text
