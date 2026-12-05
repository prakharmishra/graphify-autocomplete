"""Core background agent, workspace manager, and HTTP/Unix-socket server."""

from __future__ import annotations

import json
import logging
import os
import queue
import socket
import socketserver
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

from . import __version__
from .cache import CacheEntry, CompletionCache, RequestTracker
from .config import ServerConfig, load_workspace_overrides, resolve_related_roots
from .graph_query import GraphRetriever, RetrievedGraphContext
from .graphify_reader import GraphifyReader, GraphifySnapshot, normalize_rel_path
from .intent_reader import IntentContext, IntentReader
from .prompt_builder import build_prompt, clean_completion
from .protocol import CompletionRequest, IDEEvent
from .providers import LLMProvider, ProviderError, create_provider
from .watcher import EventBus, WorkspaceWatcher


logger = logging.getLogger(__name__)


def _graph_cache_version(
    snapshot: GraphifySnapshot,
    related: list[tuple[str, GraphifySnapshot]],
) -> str:
    """Fingerprint the open graph and every related graph so cache entries expire together."""
    parts = [str(hash(snapshot.fingerprint))]
    for label, rel_snap in related:
        parts.append(f"{label}@{rel_snap.workspace_root}:{hash(rel_snap.fingerprint)}")
    return "|".join(parts)


@dataclass
class RelatedGraphState:
    """Graphify index for one other repository in the same project."""

    label: str
    root: Path
    graphify_reader: GraphifyReader
    last_snapshot: Optional[GraphifySnapshot] = None


@dataclass
class WorkspaceState:
    """Per-workspace Graphify index, intent context, and recent editor activity."""

    root: Path
    graphify_reader: GraphifyReader
    intent_reader: IntentReader
    recent_files: deque[str] = field(default_factory=lambda: deque(maxlen=10))
    lock: threading.RLock = field(default_factory=threading.RLock)
    last_snapshot: Optional[GraphifySnapshot] = None
    last_intent: Optional[IntentContext] = None
    explicit_intent_file: Optional[str] = None
    related: list[RelatedGraphState] = field(default_factory=list)

    def ensure_loaded(self, force: bool = False) -> tuple[GraphifySnapshot, IntentContext]:
        with self.lock:
            snap = self.graphify_reader.load(force=force)
            intent = self.intent_reader.load(
                explicit_path=self.explicit_intent_file, force=force
            )
            for rel in self.related:
                rel.last_snapshot = rel.graphify_reader.load(force=force)
            self.last_snapshot = snap
            self.last_intent = intent
            return snap, intent

    def related_snapshots(self) -> list[tuple[str, GraphifySnapshot]]:
        with self.lock:
            loaded: list[tuple[str, GraphifySnapshot]] = []
            for rel in self.related:
                if rel.last_snapshot is not None:
                    loaded.append((rel.label, rel.last_snapshot))
            return loaded

    def record_file_focus(self, file_path: str) -> None:
        rel = normalize_rel_path(file_path, self.root)
        if not rel:
            return
        with self.lock:
            if rel in self.recent_files:
                self.recent_files.remove(rel)
            self.recent_files.appendleft(rel)


class AutocompleteAgent:
    """IDE-agnostic background agent serving completions and listening to events."""

    def __init__(
        self,
        config: ServerConfig,
        provider: Optional[LLMProvider] = None,
    ) -> None:
        self.config = config
        self.provider: LLMProvider = provider or create_provider(config)
        self.retriever = GraphRetriever()
        self.cache = CompletionCache(
            max_entries=config.cache_max_entries,
            ttl_sec=config.cache_ttl_sec,
        )
        self.tracker = RequestTracker()
        self.event_bus = EventBus()
        self._workspaces_lock = threading.RLock()
        self._workspaces: dict[str, WorkspaceState] = {}
        self.watcher = WorkspaceWatcher(
            poll_callback=self.poll_workspaces,
            interval_sec=config.watch_interval_sec,
        )

        if config.default_workspace:
            self.get_or_register_workspace(config.default_workspace)

    def start_background(self) -> None:
        self.watcher.start()

    def stop_background(self) -> None:
        self.watcher.stop()

    def get_or_register_workspace(self, workspace_root: str) -> WorkspaceState:
        raw = (workspace_root or self.config.default_workspace or "").strip()
        if not raw:
            raise ValueError("workspace_root is required")
        resolved = Path(raw).expanduser().resolve()
        key = str(resolved)
        with self._workspaces_lock:
            ws = self._workspaces.get(key)
            if ws is None:
                overrides = load_workspace_overrides(resolved)
                graphify_dir = str(overrides.get("graphify_dir") or self.config.graphify_dir)
                intent_files_raw = overrides.get("intent_files")
                intent_files = (
                    tuple(str(x) for x in intent_files_raw)
                    if isinstance(intent_files_raw, list) and intent_files_raw
                    else self.config.intent_files
                )
                related_roots = resolve_related_roots(
                    resolved,
                    overrides,
                    extra_paths=self.config.related_roots_env,
                    default_graphify_dir=graphify_dir,
                )
                ws = WorkspaceState(
                    root=resolved,
                    graphify_reader=GraphifyReader(resolved, graphify_dir=graphify_dir),
                    intent_reader=IntentReader(
                        resolved,
                        candidate_files=intent_files,
                        max_chars=self.config.max_intent_chars,
                    ),
                    related=[
                        RelatedGraphState(
                            label=root.label,
                            root=root.path,
                            graphify_reader=GraphifyReader(root.path, graphify_dir=root.graphify_dir),
                        )
                        for root in related_roots
                    ],
                )
                snap, intent = ws.ensure_loaded(force=True)
                self._workspaces[key] = ws
                for rel in ws.related:
                    rsnap = rel.last_snapshot
                    logger.info(
                        "Related graph %s at %s available=%s nodes=%s",
                        rel.label,
                        rel.root,
                        rsnap.available if rsnap else False,
                        rsnap.node_count if rsnap else 0,
                    )
                self.event_bus.publish(
                    "workspace.ready",
                    key,
                    {
                        "graphify_available": snap.available,
                        "nodes": snap.node_count,
                        "edges": snap.edge_count,
                        "documents": snap.document_count,
                        "intent_file": intent.file_path,
                        "related_roots": self._related_status(ws),
                    },
                )
            return ws

    def poll_workspaces(self) -> None:
        with self._workspaces_lock:
            workspaces = list(self._workspaces.items())

        for key, ws in workspaces:
            with ws.lock:
                local_changed = ws.graphify_reader.has_changed()
                related_changed: list[RelatedGraphState] = []
                snap = ws.last_snapshot
                if local_changed:
                    snap = ws.graphify_reader.load(force=True)
                    ws.last_snapshot = snap
                for rel in ws.related:
                    if rel.graphify_reader.has_changed():
                        rel.last_snapshot = rel.graphify_reader.load(force=True)
                        related_changed.append(rel)
                if local_changed or related_changed:
                    evicted = self.cache.invalidate_workspace(key)
                    node_count = snap.node_count if snap else 0
                    doc_count = snap.document_count if snap else 0
                    logger.info(
                        "Reloaded Graphify artifacts for %s (nodes=%d, docs=%d, related=%d, evicted=%d)",
                        key,
                        node_count,
                        doc_count,
                        len(related_changed),
                        evicted,
                    )
                    self.event_bus.publish(
                        "graph.reloaded",
                        key,
                        {
                            "nodes": node_count,
                            "edges": snap.edge_count if snap else 0,
                            "documents": doc_count,
                            "discovered_files": list(snap.discovered_files) if snap else [],
                            "related": self._related_status(ws),
                        },
                    )
                if ws.intent_reader.has_changed(ws.explicit_intent_file):
                    intent = ws.intent_reader.load(
                        explicit_path=ws.explicit_intent_file, force=True
                    )
                    ws.last_intent = intent
                    evicted = self.cache.invalidate_workspace(key)
                    logger.info(
                        "Reloaded active task/goal file for %s (%s, evicted=%d)",
                        key,
                        intent.file_path or "none",
                        evicted,
                    )
                    self.event_bus.publish(
                        "goal.reloaded",
                        key,
                        {
                            "intent_file": intent.file_path,
                            "tickets": list(intent.ticket_ids),
                        },
                    )

    def handle_event(self, evt: IDEEvent) -> dict[str, Any]:
        ws = self.get_or_register_workspace(evt.workspace_root)
        key = str(ws.root)
        event_name = evt.event.strip().lower()

        if evt.file_path:
            ws.record_file_focus(evt.file_path)

        if event_name in {"buffer.save", "buffer.change"} and evt.file_path:
            rel = normalize_rel_path(evt.file_path, ws.root)
            self.cache.invalidate_file(key, rel)
            # Check if saved file is the active intent/goal file
            if ws.intent_reader.has_changed(ws.explicit_intent_file):
                intent = ws.intent_reader.load(explicit_path=ws.explicit_intent_file, force=True)
                ws.last_intent = intent
                self.cache.invalidate_workspace(key)
                self.event_bus.publish(
                    "goal.reloaded",
                    key,
                    {"intent_file": intent.file_path, "tickets": list(intent.ticket_ids)},
                )
        elif event_name in {"goal.updated", "task.updated", "intent.updated"}:
            if evt.file_path:
                ws.explicit_intent_file = evt.file_path
            intent = ws.intent_reader.load(explicit_path=ws.explicit_intent_file, force=True)
            ws.last_intent = intent
            self.cache.invalidate_workspace(key)
            self.event_bus.publish(
                "goal.reloaded",
                key,
                {"intent_file": intent.file_path, "tickets": list(intent.ticket_ids)},
            )
        elif event_name in {"git.changed", "reload", "graph.reload"}:
            snap, intent = ws.ensure_loaded(force=True)
            self.cache.invalidate_workspace(key)
            self.event_bus.publish(
                "graph.reloaded",
                key,
                {
                    "nodes": snap.node_count,
                    "edges": snap.edge_count,
                    "documents": snap.document_count,
                    "intent_file": intent.file_path,
                },
            )
        elif event_name == "buffer.focus":
            # Pre-warm workspace index in background
            ws.ensure_loaded(force=False)

        snap, intent = ws.ensure_loaded(force=False)
        return {
            "ok": True,
            "event": event_name,
            "workspace_root": key,
            "graphify": {
                "available": snap.available,
                "nodes": snap.node_count,
                "edges": snap.edge_count,
                "documents": snap.document_count,
            },
            "intent_file": intent.file_path,
        }

    def inspect_context(self, req: CompletionRequest) -> dict[str, Any]:
        ws = self.get_or_register_workspace(req.workspace_root)
        snap, intent = self._load_for_request(ws, req)
        related = ws.related_snapshots()
        graph_ctx = self.retriever.retrieve(
            snapshot=snap,
            file_path=req.file_path,
            prefix=req.prefix,
            suffix=req.suffix,
            intent_tokens=intent.keywords,
            max_chars=self.config.max_graph_context_chars,
        )
        related_ctx = self.retriever.retrieve_related(
            snapshots=related,
            file_path=req.file_path,
            prefix=req.prefix,
            suffix=req.suffix,
            intent_tokens=intent.keywords,
            file_nodes=graph_ctx.file_nodes,
            max_chars=self.config.max_related_graph_chars,
        )
        return {
            "workspace_root": str(ws.root),
            "graphify": {
                "available": snap.available,
                "graph_json_present": snap.graph_json_present,
                "report_present": snap.report_present,
                "discovered_files": list(snap.discovered_files),
                "node_count": snap.node_count,
                "edge_count": snap.edge_count,
                "document_count": snap.document_count,
            },
            "intent": {
                "found": intent.found,
                "file_path": intent.file_path,
                "ticket_ids": list(intent.ticket_ids),
                "mentioned_files": list(intent.mentioned_files),
                "mentioned_symbols": list(intent.mentioned_symbols),
                "rendered_text": intent.rendered_text,
            },
            "retrieved_graph": {
                "file_nodes": [n.label for n in graph_ctx.file_nodes],
                "neighbor_nodes": [n.label for n in graph_ctx.neighbor_nodes],
                "docs_used": graph_ctx.docs_used,
                "communities_matched": graph_ctx.communities_matched,
                "rendered_text": graph_ctx.rendered_text,
            },
            "related_roots": self._related_status(ws),
            "retrieved_related": {
                "nodes": list(related_ctx.tagged_labels),
                "rendered_text": related_ctx.rendered_text,
            },
        }

    def complete(self, req: CompletionRequest) -> dict[str, Any]:
        started = time.monotonic()
        ws = self.get_or_register_workspace(req.workspace_root)
        key = str(ws.root)
        rel_file = normalize_rel_path(req.file_path, ws.root)
        ws.record_file_focus(rel_file)

        seq = self.tracker.begin(key, rel_file)
        snap, intent = self._load_for_request(ws, req)
        related = ws.related_snapshots()

        graph_version = _graph_cache_version(snap, related)
        intent_version = f"{intent.file_path}:{intent.mtime_ns}"
        cache_key = CompletionCache.make_key(
            workspace_root=key,
            file_path=rel_file,
            prefix=req.prefix,
            suffix=req.suffix,
            graph_version=graph_version,
            intent_version=intent_version,
            multiline=req.multiline,
        )

        cached = self.cache.get(cache_key)
        if cached is not None:
            latency_ms = int((time.monotonic() - started) * 1000)
            return {
                "request_id": req.request_id,
                "completion": cached.value,
                "cached": True,
                "cancelled": False,
                "latency_ms": latency_ms,
                "context_summary": {
                    "graph_nodes_used": list(cached.graph_nodes_used),
                    "docs_used": list(cached.docs_used),
                    "intent_file": cached.intent_file,
                    "graphify_available": snap.available,
                    "related_nodes_used": list(cached.related_nodes_used),
                },
            }

        graph_ctx: RetrievedGraphContext = self.retriever.retrieve(
            snapshot=snap,
            file_path=rel_file,
            prefix=req.prefix,
            suffix=req.suffix,
            intent_tokens=intent.keywords,
            max_chars=self.config.max_graph_context_chars,
        )
        related_ctx: RetrievedGraphContext = self.retriever.retrieve_related(
            snapshots=related,
            file_path=rel_file,
            prefix=req.prefix,
            suffix=req.suffix,
            intent_tokens=intent.keywords,
            file_nodes=graph_ctx.file_nodes,
            max_chars=self.config.max_related_graph_chars,
        )

        if self.tracker.is_stale(key, rel_file, seq, req.request_id):
            return {
                "request_id": req.request_id,
                "completion": "",
                "cached": False,
                "cancelled": True,
                "latency_ms": int((time.monotonic() - started) * 1000),
            }

        with ws.lock:
            recent = list(ws.recent_files)[: self.config.max_recent_files]

        built = build_prompt(
            req=req,
            graph_ctx=graph_ctx,
            intent_ctx=intent,
            recent_files=recent,
            max_prefix_chars=self.config.max_prefix_chars,
            max_suffix_chars=self.config.max_suffix_chars,
            related_ctx=related_ctx,
        )

        max_tokens = req.max_tokens or self.config.default_max_tokens
        result = self.provider.generate(
            system_prompt=built.system_prompt,
            user_prompt=built.user_prompt,
            max_tokens=max_tokens,
            temperature=self.config.temperature,
        )

        if self.tracker.is_stale(key, rel_file, seq, req.request_id):
            return {
                "request_id": req.request_id,
                "completion": "",
                "cached": False,
                "cancelled": True,
                "latency_ms": int((time.monotonic() - started) * 1000),
            }

        cleaned = clean_completion(
            raw_text=result.text,
            prefix=req.prefix,
            suffix=req.suffix,
            multiline=req.multiline,
        )

        nodes_used = tuple(
            dict.fromkeys([*(n.label for n in graph_ctx.file_nodes), *(n.label for n in graph_ctx.neighbor_nodes)])
        )[:15]
        docs_used = tuple(graph_ctx.docs_used)
        related_used = tuple(dict.fromkeys(related_ctx.tagged_labels))[:15]

        if cleaned:
            self.cache.put(
                cache_key,
                CacheEntry(
                    value=cleaned,
                    created_at=time.monotonic(),
                    docs_used=docs_used,
                    graph_nodes_used=nodes_used,
                    intent_file=intent.file_path,
                    related_nodes_used=related_used,
                ),
            )

        latency_ms = int((time.monotonic() - started) * 1000)
        return {
            "request_id": req.request_id,
            "completion": cleaned,
            "cached": False,
            "cancelled": False,
            "latency_ms": latency_ms,
            "provider": result.provider,
            "model": result.model,
            "context_summary": {
                "graph_nodes_used": list(nodes_used),
                "docs_used": list(docs_used),
                "intent_file": intent.file_path,
                "graphify_available": snap.available,
                "related_nodes_used": list(related_used),
            },
        }

    def health(self) -> dict[str, Any]:
        with self._workspaces_lock:
            ws_items = list(self._workspaces.items())
        workspaces_info: dict[str, Any] = {}
        for key, ws in ws_items:
            snap = ws.last_snapshot
            intent = ws.last_intent
            workspaces_info[key] = {
                "graphify_available": snap.available if snap else False,
                "graph_json_present": snap.graph_json_present if snap else False,
                "report_present": snap.report_present if snap else False,
                "nodes": snap.node_count if snap else 0,
                "edges": snap.edge_count if snap else 0,
                "documents": snap.document_count if snap else 0,
                "intent_file": intent.file_path if intent else None,
                "recent_files": list(ws.recent_files),
                "related_roots": self._related_status(ws),
            }

        return {
            "status": "ok",
            "version": __version__,
            "pid": os.getpid(),
            "provider": self.provider.name,
            "model": self.provider.model,
            "cache_entries": self.cache.size(),
            "workspaces": workspaces_info,
        }

    def _related_status(self, ws: WorkspaceState) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for rel in ws.related:
            snap = rel.last_snapshot
            rows.append(
                {
                    "label": rel.label,
                    "path": str(rel.root),
                    "graphify_dir": rel.graphify_reader.graphify_dir_name,
                    "graphify_available": bool(snap and snap.available),
                    "nodes": snap.node_count if snap else 0,
                }
            )
        return rows

    def _load_for_request(
        self, ws: WorkspaceState, req: CompletionRequest
    ) -> tuple[GraphifySnapshot, IntentContext]:
        with ws.lock:
            if req.intent_file:
                ws.explicit_intent_file = req.intent_file
            return ws.ensure_loaded(force=False)


class _RequestHandler(BaseHTTPRequestHandler):
    """HTTP/1.1 JSON + SSE request handler backed by `AutocompleteAgent`."""

    server_version = f"GraphifyAutocomplete/{__version__}"
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        logger.debug("%s - %s", self.address_string(), format % args)

    @property
    def agent(self) -> AutocompleteAgent:
        return self.server.agent  # type: ignore[attr-defined]

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length_str = self.headers.get("Content-Length", "0")
        try:
            length = int(length_str)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length") from exc
        if length <= 0:
            return {}
        if length > 4 * 1024 * 1024:
            raise ValueError("Request body too large (> 4MB)")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in {"/health", "/v1/health"}:
            self._send_json(HTTPStatus.OK, self.agent.health())
            return
        if path == "/v1/events":
            self._handle_sse()
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        try:
            body = self._read_json_body()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        try:
            if path == "/v1/complete":
                req = CompletionRequest.from_dict(body)
                result = self.agent.complete(req)
                self._send_json(HTTPStatus.OK, result)
                return

            if path == "/v1/context":
                req = CompletionRequest.from_dict(body)
                result = self.agent.inspect_context(req)
                self._send_json(HTTPStatus.OK, result)
                return

            if path == "/v1/events":
                evt = IDEEvent.from_dict(body)
                result = self.agent.handle_event(evt)
                self._send_json(HTTPStatus.OK, result)
                return

            if path == "/v1/cancel":
                req_id = str(body.get("request_id") or "")
                self.agent.tracker.cancel_request_id(req_id)
                self._send_json(HTTPStatus.OK, {"ok": True, "request_id": req_id})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except ProviderError as exc:
            logger.warning("Provider error on %s: %s", path, exc)
            self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
        except Exception as exc:
            logger.exception("Unhandled error on %s", path)
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def _handle_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        sub = self.agent.event_bus.subscribe()
        try:
            hello = json.dumps({"status": "connected", "version": __version__})
            self.wfile.write(f"event: connected\ndata: {hello}\n\n".encode("utf-8"))
            self.wfile.flush()
            while True:
                try:
                    evt = sub.get(timeout=15.0)
                    payload = json.dumps(
                        {
                            "event": evt.event,
                            "workspace_root": evt.workspace_root,
                            "data": evt.data,
                            "timestamp": evt.timestamp,
                        }
                    )
                    chunk = f"event: {evt.event}\ndata: {payload}\n\n".encode("utf-8")
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": heartbeat\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.agent.event_bus.unsubscribe(sub)


class GraphifyHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], agent: AutocompleteAgent) -> None:
        self.agent = agent
        super().__init__(server_address, _RequestHandler)


if hasattr(socketserver, "UnixStreamServer"):

    class GraphifyUnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True

        def __init__(self, socket_path: str, agent: AutocompleteAgent) -> None:
            self.agent = agent
            sock_file = Path(socket_path)
            if sock_file.exists():
                sock_file.unlink()
            sock_file.parent.mkdir(parents=True, exist_ok=True)
            super().__init__(socket_path, _RequestHandler)

        def server_bind(self) -> None:
            super().server_bind()
            self.server_name = "localhost"
            self.server_port = 0


def run_server(config: ServerConfig) -> None:
    """Start the background autocomplete server and block until interrupted."""
    agent = AutocompleteAgent(config)
    agent.start_background()

    servers: list[socketserver.BaseServer] = []
    http_srv = GraphifyHTTPServer((config.host, config.port), agent)
    servers.append(http_srv)
    actual_port = http_srv.server_address[1]
    logger.info(
        "Graphify Autocomplete server v%s listening on http://%s:%d (provider=%s, model=%s)",
        __version__,
        config.host,
        actual_port,
        agent.provider.name,
        agent.provider.model,
    )

    if config.unix_socket and hasattr(socketserver, "UnixStreamServer"):
        unix_srv = GraphifyUnixHTTPServer(config.unix_socket, agent)
        servers.append(unix_srv)
        t_unix = threading.Thread(
            target=unix_srv.serve_forever,
            name="graphify-unix-http",
            daemon=True,
        )
        t_unix.start()
        logger.info("Also listening on Unix socket %s", config.unix_socket)

    try:
        http_srv.serve_forever()
    except KeyboardInterrupt:
        logger.info("Shutting down Graphify Autocomplete server...")
    finally:
        agent.stop_background()
        for srv in servers:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass
        if config.unix_socket:
            try:
                Path(config.unix_socket).unlink(missing_ok=True)
            except OSError:
                pass
