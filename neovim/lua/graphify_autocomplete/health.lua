local client = require("graphify_autocomplete.client")
local config = require("graphify_autocomplete.config")
local goal = require("graphify_autocomplete.goal")

local M = {}

function M.check()
  local health = vim.health
  health.start("graphify_autocomplete")

  if vim.fn.has("nvim-0.9") == 1 then
    health.ok("Neovim >= 0.9")
  else
    health.error("Neovim >= 0.9 is required")
  end

  if vim.fn.executable("curl") == 1 then
    health.ok("curl found")
  else
    health.error("curl executable is required for async server requests")
  end

  if vim.fn.executable(config.options.python_cmd) == 1 then
    health.ok("Python found: " .. tostring(config.options.python_cmd))
  else
    health.warn("Python executable not found (" .. tostring(config.options.python_cmd) .. "); auto-start disabled unless server runs externally")
  end

  local server_dir = client.detect_server_dir()
  if server_dir then
    health.ok("Server package found: " .. server_dir)
  else
    health.warn("Server package directory not auto-detected; set `server_path` or run server externally")
  end

  local ws = client.find_workspace_root()
  health.info("Active workspace root: " .. ws)

  local graphify_out = ws .. "/graphify-out"
  if vim.fn.isdirectory(graphify_out) == 1 then
    health.ok("graphify-out/ directory present")
    if vim.fn.filereadable(graphify_out .. "/graph.json") == 1 then
      health.ok("graphify-out/graph.json present")
    else
      health.warn("graphify-out/graph.json missing (run `graphify` on your codebase)")
    end
    if vim.fn.filereadable(graphify_out .. "/GRAPH_REPORT.md") == 1 then
      health.ok("graphify-out/GRAPH_REPORT.md present")
    else
      health.info("graphify-out/GRAPH_REPORT.md not found (optional but recommended)")
    end
  else
    health.warn("graphify-out/ directory not found in workspace. Run Graphify first.")
  end

  local git_hooks = ws .. "/.git/hooks"
  if vim.fn.isdirectory(git_hooks) == 1 then
    local has_post_commit = vim.fn.filereadable(git_hooks .. "/post-commit") == 1
    local has_post_checkout = vim.fn.filereadable(git_hooks .. "/post-checkout") == 1
    if has_post_commit and has_post_checkout then
      health.ok("Git post-commit & post-checkout hooks present")
    else
      health.warn("Graphify git hooks not detected in .git/hooks/. Run `graphify hook install`.")
    end
  end

  local active_goal = goal.find_active_file(ws)
  if active_goal then
    health.ok("Active task/goal file detected: " .. active_goal)
  else
    health.info("No TASK.md / GOAL.md / SESSION.md found (create one with `:GraphifyTask`)")
  end
end

return M
