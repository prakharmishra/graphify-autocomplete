# Graphify Autocomplete Server Protocol (`v1`)

`graphify-autocomplete-server` is an IDE-agnostic HTTP/JSON + Server-Sent Events (SSE) background agent (also optionally bound to a Unix domain socket via `--socket`). Any editor or IDE plugin (Neovim, VS Code, Zed, Emacs, JetBrains) can connect to the same running daemon.

Base URL (default): `http://127.0.0.1:42890`

---

## 1. Health & Workspace Status

`GET /v1/health`

Returns server version, active LLM provider/model, cache statistics, and all registered workspaces.

```json
{
  "status": "ok",
  "version": "0.1.0",
  "pid": 12345,
  "provider": "gemini",
  "model": "gemini-2.5-flash",
  "cache_entries": 14,
  "workspaces": {
    "/Users/dev/my-repo": {
      "graphify_available": true,
      "graph_json_present": true,
      "report_present": true,
      "nodes": 412,
      "edges": 1105,
      "documents": 9,
      "intent_file": "TASK.md",
      "recent_files": ["api/gateway.py", "api/ratelimit.py"],
      "related_roots": [
        {
          "label": "order-service",
          "path": "/Users/dev/order-service",
          "graphify_dir": "graphify-out",
          "graphify_available": true,
          "nodes": 86
        }
      ]
    }
  }
}
```

---

## 2. Request Inline Completion

`POST /v1/complete`

### Request Body

```json
{
  "workspace_root": "/Users/dev/my-repo",
  "file_path": "api/gateway.py",
  "language": "python",
  "prefix": "def handle_request(req):\n    if not ",
  "suffix": "\n    return ok()",
  "cursor": { "line": 2, "col": 11 },
  "trigger": "auto",
  "max_tokens": 128,
  "multiline": true,
  "request_id": "nvim-42-1",
  "intent_file": null,
  "client_name": "neovim"
}
```

### Response Body

```json
{
  "request_id": "nvim-42-1",
  "completion": "token_bucket.allow(req.client_ip):",
  "cached": false,
  "cancelled": false,
  "latency_ms": 135,
  "provider": "gemini",
  "model": "gemini-2.5-flash",
  "context_summary": {
    "graph_nodes_used": ["handle_request", "TokenBucket.allow"],
    "docs_used": ["GRAPH_REPORT.md", "wiki/community_gateway.md"],
    "intent_file": "TASK.md",
    "graphify_available": true,
    "related_nodes_used": ["order-service: CreateOrderRequest", "order-service: amount"]
  }
}
```

---

## 3. Inspect Retrieved Context

`POST /v1/context`

Accepts the same request body as `/v1/complete` and returns the exact Graphify nodes, edges, `GRAPH_REPORT.md`/`wiki/` excerpts, and parsed `TASK.md`/`GOAL.md`/`SESSION.md` content selected for the cursor without invoking the LLM.

When the workspace config lists `related_roots`, the response also includes:

- `related_roots`: each sibling repo's label, resolved path, `graphify_available`, and node count. A missing checkout is reported here and is not searched.
- `retrieved_related.rendered_text`: the matching symbols from those graphs (for example a server `CreateOrderRequest` and its fields) under a separate character budget from the open repo's graph. `retrieved_related.nodes` lists the same symbols as `order-service: CreateOrderRequest`.

Related roots are read from `.graphify-autocomplete.json`, then `.graphify-autocomplete.local.json`, then `GRAPHIFY_AUTOCOMPLETE_RELATED_ROOTS`. They are not a field of this request.

---

## 4. Push IDE Lifecycle Events

`POST /v1/events`

Enables the background agent to react to editor activity, pre-warm graph caches, track recently visited files, and invalidate stale completions immediately.

```json
{
  "event": "buffer.focus",
  "workspace_root": "/Users/dev/my-repo",
  "file_path": "api/gateway.py",
  "language": "python",
  "client_name": "neovim",
  "data": {}
}
```

Supported event names:
- `workspace.open` / `workspace.register`: Registers and pre-loads `graphify-out/` and task file.
- `buffer.focus`: Records recently focused file and ensures graph index is warm.
- `buffer.change` / `buffer.save`: Invalidates cached completions for that buffer; reloads task file if modified.
- `goal.updated` / `task.updated` / `intent.updated`: Forces reload of the active `TASK.md` / `GOAL.md` / `SESSION.md`.
- `git.changed` / `reload`: Forces immediate check/reload of `graphify-out/` (e.g., after branch switch or commit).

---

## 5. Cancel In-Flight Request

`POST /v1/cancel`

```json
{ "request_id": "nvim-42-1" }
```

---

## 6. Subscribe to Background Agent Events (SSE)

`GET /v1/events`

Streams `text/event-stream` notifications emitted by the background watcher and event handler:
- `connected`
- `workspace.ready`
- `graph.reloaded` (emitted automatically when Graphify git hooks update `graphify-out/`)
- `goal.reloaded` (emitted automatically when `TASK.md` / `GOAL.md` / `SESSION.md` changes)
