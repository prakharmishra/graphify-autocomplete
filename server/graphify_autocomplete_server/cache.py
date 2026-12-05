"""LRU + TTL completion cache and per-buffer request cancellation tracker."""

from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Optional


@dataclass
class CacheEntry:
    value: str
    created_at: float
    docs_used: tuple[str, ...]
    graph_nodes_used: tuple[str, ...]
    intent_file: Optional[str]
    related_nodes_used: tuple[str, ...] = ()


class CompletionCache:
    """Thread-safe LRU cache with TTL and workspace-scoped invalidation."""

    def __init__(self, max_entries: int = 256, ttl_sec: float = 120.0) -> None:
        self.max_entries = max(1, max_entries)
        self.ttl_sec = max(1.0, ttl_sec)
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, CacheEntry] = OrderedDict()

    @staticmethod
    def make_key(
        workspace_root: str,
        file_path: str,
        prefix: str,
        suffix: str,
        graph_version: str,
        intent_version: str,
        multiline: bool,
    ) -> str:
        # Hash the tail of prefix & head of suffix to keep keys compact and fast
        h = hashlib.sha256()
        h.update(workspace_root.encode("utf-8", errors="replace"))
        h.update(b"\x00")
        h.update(file_path.encode("utf-8", errors="replace"))
        h.update(b"\x00")
        h.update(prefix[-4000:].encode("utf-8", errors="replace"))
        h.update(b"\x00")
        h.update(suffix[:1500].encode("utf-8", errors="replace"))
        h.update(b"\x00")
        h.update(graph_version.encode("utf-8", errors="replace"))
        h.update(b"\x00")
        h.update(intent_version.encode("utf-8", errors="replace"))
        h.update(b"\x001" if multiline else b"\x000")
        return f"{workspace_root}::{file_path}::{h.hexdigest()}"

    def get(self, key: str) -> Optional[CacheEntry]:
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if (now - entry.created_at) > self.ttl_sec:
                del self._entries[key]
                return None
            self._entries.move_to_end(key)
            return entry

    def put(self, key: str, entry: CacheEntry) -> None:
        with self._lock:
            self._entries[key] = entry
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def invalidate_workspace(self, workspace_root: str) -> int:
        prefix = f"{workspace_root}::"
        with self._lock:
            keys = [k for k in self._entries if k.startswith(prefix)]
            for k in keys:
                del self._entries[k]
            return len(keys)

    def invalidate_file(self, workspace_root: str, file_path: str) -> int:
        prefix = f"{workspace_root}::{file_path}::"
        with self._lock:
            keys = [k for k in self._entries if k.startswith(prefix)]
            for k in keys:
                del self._entries[k]
            return len(keys)

    def size(self) -> int:
        with self._lock:
            return len(self._entries)


class RequestTracker:
    """Tracks latest request sequence per `(workspace_root, file_path)` to drop stale completions."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seq: dict[tuple[str, str], int] = {}
        self._cancelled_ids: set[str] = set()

    def begin(self, workspace_root: str, file_path: str) -> int:
        key = (workspace_root, file_path)
        with self._lock:
            nxt = self._seq.get(key, 0) + 1
            self._seq[key] = nxt
            return nxt

    def cancel_request_id(self, request_id: str) -> None:
        if not request_id:
            return
        with self._lock:
            self._cancelled_ids.add(request_id)
            if len(self._cancelled_ids) > 1000:
                self._cancelled_ids.clear()

    def is_stale(self, workspace_root: str, file_path: str, seq: int, request_id: str = "") -> bool:
        key = (workspace_root, file_path)
        with self._lock:
            if request_id and request_id in self._cancelled_ids:
                return True
            return self._seq.get(key, 0) != seq
