# graphify-autocomplete

Context-aware AI inline autocomplete powered by **Graphify** knowledge graphs and your active task/goal notes, built with a reusable **server-client architecture** and a **Neovim** client plugin.

---

## Features

1. **Reads All Graphify-Generated Documents (`graphify-out/`)**
   - Automatically indexes `graph.json` (nodes, edges, confidence tags, communities, god nodes), `GRAPH_REPORT.md`, `wiki/**/*.md`, `obsidian/**/*.md`, and auxiliary `.json`/`.md` artifacts.
   - Maps your active file, symbols around `<CURSOR>`, and task keywords to 1-hop graph neighbors and relevant documentation sections in milliseconds.
   - Watches `graphify-out/` in the background and reloads automatically whenever Graphify's git hooks regenerate the graph.

2. **Active Developer Focus (`TASK.md` / `GOAL.md` / `SESSION.md`)**
   - Reads a local markdown file describing **what you are working on right now** (JIRA ticket description, bug report, acceptance criteria, API constraints).
   - Extracts ticket IDs, backticked symbols, and file paths to pull relevant Graphify nodes into autocomplete context—even before you type those symbols in the editor.
   - **Recommended filename:** `TASK.md` (or `.graphify/TASK.md` / `.graphify-task.md` when kept untracked), with full out-of-the-box support for `GOAL.md`, `SESSION.md`, and `FOCUS.md` (see [Naming & Discovery](#active-task-context-taskmd--goalmd--sessionmd)).

3. **Related Project Graphs (optional)**
   - A workspace can list other repos in the same project (`related_roots` in `.graphify-autocomplete.json`).
   - Autocomplete searches each sibling `graphify-out/` by the symbol at the cursor, then includes that symbol's 1-hop fields, so a frontend request class can follow the server-side type.
   - The open repo stays the default. Sibling graphs are kept separate and use their own context budget.

4. **Reusable Server-Client Architecture**
   - **`server/`**: IDE-agnostic Python background agent (`graphify_autocomplete_server`, zero required third-party dependencies, Python 3.9+) exposing an HTTP/JSON + SSE API (and optional Unix socket) documented in [docs/PROTOCOL.md](docs/PROTOCOL.md).
   - **`neovim/`**: Async non-blocking Neovim Lua plugin (`neovim/`) rendering inline ghost text via extmarks, pushing editor events (`BufEnter`, `BufWritePost`, `FocusGained`, `TextChangedI`), and auto-starting or attaching to the background daemon.
   - Designed so additional IDE adapters (VS Code, Zed, Emacs, JetBrains) can connect to the same background server later.

---

## Architecture

```mermaid
flowchart LR
    subgraph IDEs ["IDE Clients"]
        NV["Neovim Plugin (neovim/)"]
        FUTURE["Future IDEs (VS Code, Zed, etc.)"]
    end

    subgraph Server ["Background Server (server/)"]
        API["HTTP/JSON + SSE API (:42890)"]
        AGENT["Autocomplete Agent + LRU Cache"]
        GRAPH["Graphify Reader & Retriever"]
        INTENT["Task / Goal Reader"]
        WATCH["Background File Watcher"]
        LLM["LLM Provider (Gemini / OpenAI / Anthropic / Local)"]
    end

    subgraph Repo ["Your Repository"]
        GOUT["graphify-out/ (graph.json, GRAPH_REPORT.md, wiki/)"]
        TASK["TASK.md / GOAL.md / SESSION.md"]
        HOOKS[".git/hooks (post-commit, post-checkout)"]
    end

    NV <-->|"/v1/complete, /v1/events, /v1/context"| API
    FUTURE -.-> API
    API --> AGENT
    AGENT --> GRAPH
    AGENT --> INTENT
    AGENT --> LLM
    WATCH -->|polls mtime| GOUT
    WATCH -->|polls mtime| TASK
    HOOKS -->|updates| GOUT
```

---

## Prerequisites

Before using `graphify-autocomplete` in a project, you should already have **Graphify** set up on your codebase with its Git hooks installed:

1. **Generate the Graphify knowledge graph** in your repository root so `graphify-out/` exists (`graph.json`, `GRAPH_REPORT.md`, and optional `wiki/` / `obsidian/` exports):
   ```bash
   # Using Graphify CLI (or /graphify in your AI coding assistant)
   graphify .
   ```
2. **Install Graphify Git hooks** so `graphify-out/` stays automatically synchronized on commits and branch switches:
   ```bash
   graphify hook install
   ```
   Verify hooks are active with `graphify hook status`. This ensures `post-commit` and `post-checkout` incrementally refresh `graphify-out/`, which the `graphify-autocomplete` background server detects and reloads automatically.
3. **Runtime requirements**:
   - **Python 3.9+** (zero external `pip` packages required for the server)
   - **Neovim 0.9+** (0.10+ recommended for `virt_text_pos = "inline"`) and `curl`
   - An LLM API key (`GEMINI_API_KEY`, `OPENAI_API_KEY`, or `ANTHROPIC_API_KEY`), or a local OpenAI-compatible server (e.g., Ollama / vLLM).

---

## Project Layout

```text
graphify-autocomplete/
├── neovim/                          # Neovim plugin (Lua)
│   ├── plugin/graphify_autocomplete.lua
│   ├── lua/graphify_autocomplete/
│   │   ├── init.lua
│   │   ├── config.lua
│   │   ├── client.lua
│   │   ├── ghost_text.lua
│   │   ├── events.lua
│   │   ├── goal.lua
│   │   └── health.lua
│   └── doc/graphify_autocomplete.txt
├── server/                          # Reusable IDE-agnostic background server (Python)
│   ├── pyproject.toml
│   ├── graphify_autocomplete_server/
│   └── tests/
├── docs/
│   └── PROTOCOL.md                  # HTTP/SSE protocol for future IDE integrations
└── README.md
```

---

## Neovim Installation & Setup

### Using `lazy.nvim`

If you cloned this repository locally (or point to the repo's `neovim` subdirectory using `rtp` / `dir`):

```lua
{
  dir = "/path/to/graphify-autocomplete/neovim",
  name = "graphify-autocomplete",
  event = "InsertEnter",
  cmd = {
    "GraphifyCompleteStart",
    "GraphifyCompleteStatus",
    "GraphifyCompleteContext",
    "GraphifyTask",
    "GraphifyGoal",
    "GraphifySession",
  },
  opts = {
    provider = "gemini", -- or "openai", "anthropic", "mock"
    -- model = "gemini-2.5-flash",
    debounce_ms = 180,
    multiline = true,
    auto_start_server = true,
  },
}
```

> **Note:** When pointing to a Git repo with `lazy.nvim` once published, use `config = function() require("graphify_autocomplete").setup({...}) end` and ensure `neovim/` is on Neovim's `runtimepath` (e.g. `rtp = "neovim"` in `lazy.nvim` if installing from the monorepo root).

### Default Keymaps (Insert Mode)

| Keymap | Action | Notes |
| --- | --- | --- |
| `<Tab>` | Accept full suggestion | Falls back to normal `<Tab>` when no ghost text is shown |
| `<C-Right>` | Accept next word | Keeps remaining suggestion visible |
| `<M-l>` | Accept current line | Keeps remaining lines visible |
| `<C-]>` | Dismiss suggestion | Cancels active request & clears ghost text |
| `<M-\>` | Manual trigger | Requests completion immediately |

All keymaps are customizable via `keymaps = { ... }` in `setup()`. Set any keymap to `false` to disable it.

### Neovim Commands

- `:GraphifyCompleteStart` — Start or attach to the background server
- `:GraphifyCompleteStop` — Stop the Neovim-managed background server
- `:GraphifyCompleteStatus` — Show server status, provider, and indexed Graphify stats
- `:GraphifyCompleteContext` — Preview the exact Graphify nodes, `GRAPH_REPORT.md`/`wiki/` snippets, and active task sent for the current cursor
- `:GraphifyCompleteReload` — Force-reload `graphify-out/` and the active task file
- `:GraphifyCompleteToggle` / `:GraphifyCompleteEnable` / `:GraphifyCompleteDisable`
- `:GraphifyTask [filename]` (aliases `:GraphifyGoal`, `:GraphifySession`) — Open or create your current task context file in a split
- `:checkhealth graphify_autocomplete` — Verify Neovim, `curl`, `python3`, `graphify-out/`, `.git/hooks/`, and active task file

---

## Active Task Context (`TASK.md` / `GOAL.md` / `SESSION.md`)

### Recommended Naming

While `GOAL.md` and `SESSION.md` are fully supported, **`TASK.md`** (or **`.graphify/TASK.md`** / **`.graphify-task.md`** if you want to keep it gitignored per developer) is recommended because it maps directly to JIRA tickets, bugs, and immediate implementation specs without colliding with repo-level `GOAL.md` roadmap docs.

The server searches each workspace in priority order (first match wins, or set an explicit `intent_file`):

1. `.graphify/TASK.md`, `.graphify/SESSION.md`, `.graphify/GOAL.md`
2. `TASK.md`, `SESSION.md`, `GOAL.md`, `FOCUS.md`
3. `.graphify-task.md`, `.graphify-session.md`, `.graphify-goal.md`

### Example `TASK.md`

```markdown
# PROJ-412: Add IP Rate Limiting to API Gateway

## Summary
Enforce per-client IP rate limits in `api/gateway.py` using `TokenBucket.allow`.
Return HTTP 429 with `Retry-After` header when quota is exceeded.

## Constraints
- Reuse existing `RateLimitConfig` in `config/settings.py`.
- Bypass rate limit for internal healthcheck routes.
```

Any backticked symbols (`TokenBucket.allow`), file paths (`api/gateway.py`), and ticket terms are automatically extracted and used to query `graphify-out/` so autocomplete pulls the right dependencies into context immediately.

---

## Running the Server Standalone (for Multi-IDE Reuse)

You can run the background server independently (e.g., via terminal, `tmux`, `launchd`, or `systemd`) and let Neovim (and future IDE clients) attach to it:

```bash
export GEMINI_API_KEY="your-key-here"
PYTHONPATH=server python3 -m graphify_autocomplete_server --host 127.0.0.1 --port 42890
```

Or install it as a CLI command:

```bash
pip install -e ./server
graphify-autocomplete-server --provider gemini --model gemini-2.5-flash
```

### Supported Providers & Environment Variables

| Provider | `--provider` | Required Env Var | Default Model |
| --- | --- | --- | --- |
| Google Gemini | `gemini` | `GEMINI_API_KEY` or `GOOGLE_API_KEY` | `gemini-2.5-flash` |
| OpenAI / Compatible | `openai` | `OPENAI_API_KEY` (optional for local) | `gpt-4o-mini` |
| Anthropic | `anthropic` | `ANTHROPIC_API_KEY` | `claude-3-5-haiku-latest` |
| Local Offline Mock | `mock` | None | `mock-graphify-v1` |

#### Using Ollama / Local OpenAI-Compatible Models

```bash
PYTHONPATH=server python3 -m graphify_autocomplete_server \
  --provider openai \
  --base-url http://127.0.0.1:11434/v1 \
  --model qwen2.5-coder:7b
```

#### Optional Per-Workspace Config (`.graphify-autocomplete.json`)

Place `.graphify-autocomplete.json` in your repository root to customize settings per project:

```json
{
  "graphify_dir": "graphify-out",
  "intent_files": [".graphify/TASK.md", "TASK.md", "GOAL.md", "SESSION.md"],
  "related_roots": [
    "../order-service",
    { "path": "../api-gateway", "name": "api-gateway", "graphify_dir": "graphify-out" }
  ]
}
```

`graphify_dir` and `intent_files` keep their previous meaning: where this repo's Graphify artifacts live, and which task notes to search. `related_roots` is optional. When it is omitted, autocomplete reads only this checkout.

### Related project graphs

Use `related_roots` when the type you are editing lives in another repo of the same project. A frontend `CreateOrderRequest` can then be completed from the matching class in `../order-service/graphify-out/`, including that class's 1-hop fields.

- A string is a path to another repo root. An object can set `path`, a prompt `name`, and that repo's `graphify_dir`. A string entry uses this workspace's `graphify_dir` (default `graphify-out`).
- Relative paths resolve from the open workspace. The open workspace itself is ignored, and duplicate resolved paths are skipped.
- Each related repo keeps its own graph. Node ids are not merged across repos.
- A missing directory, or a repo with no `graphify-out/`, stays listed in `/v1/health` as unavailable and is left out of retrieval.
- Machine-specific paths go in an untracked `.graphify-autocomplete.local.json` using the same keys. Its `related_roots` are appended after the shared list. Other keys in the local file replace the shared value.
- `GRAPHIFY_AUTOCOMPLETE_RELATED_ROOTS` (comma-separated paths) is appended the same way.

Commit `.graphify-autocomplete.json` when every path in it is portable (`../order-service`, not an absolute home-directory path). Commit `graphify-out/` in each service repo so a fresh clone already has the graph the hooks refresh. Leave `.graphify-autocomplete.local.json` and per-developer task notes (`.graphify/TASK.md`, `.graphify-task.md`, `SESSION.md`) untracked.

---

## Development & Tests

Run the server test suite with Python's standard library `unittest`:

```bash
PYTHONPATH=server python3 -m unittest discover -s server/tests -v
```

---

## License

GNU General Public License v3.0 — see [LICENSE](LICENSE).
