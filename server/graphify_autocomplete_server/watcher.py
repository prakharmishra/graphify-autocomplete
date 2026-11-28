"""Background event bus and workspace file watcher for Graphify & intent changes."""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ServerEvent:
    event: str
    workspace_root: str
    data: dict[str, Any]
    timestamp: float


class EventBus:
    """Pub/sub event bus supporting SSE subscribers across multiple IDE clients."""

    def __init__(self, max_queue_size: int = 128) -> None:
        self._lock = threading.Lock()
        self._subscribers: list[queue.Queue[ServerEvent]] = []
        self._max_queue_size = max_queue_size

    def subscribe(self) -> queue.Queue[ServerEvent]:
        q: queue.Queue[ServerEvent] = queue.Queue(maxsize=self._max_queue_size)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[ServerEvent]) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def publish(self, event: str, workspace_root: str, data: Optional[dict[str, Any]] = None) -> None:
        evt = ServerEvent(
            event=event,
            workspace_root=workspace_root,
            data=data or {},
            timestamp=time.time(),
        )
        with self._lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait(evt)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(evt)
                except queue.Empty:
                    pass


class WorkspaceWatcher:
    """Background daemon polling registered workspaces for Graphify & task file updates."""

    def __init__(
        self,
        poll_callback: Callable[[], None],
        interval_sec: float = 2.0,
    ) -> None:
        self._poll_callback = poll_callback
        self._interval_sec = max(0.5, interval_sec)
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="graphify-workspace-watcher",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _run(self) -> None:
        while not self._stop_event.wait(self._interval_sec):
            try:
                self._poll_callback()
            except Exception:
                logger.exception("Error during workspace watcher poll")
