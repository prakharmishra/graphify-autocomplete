local client = require("graphify_autocomplete.client")
local config = require("graphify_autocomplete.config")

local M = {}

local DEFAULT_TEMPLATE = [[# Active Task / Focus

## Ticket / Objective
- Ticket: PROJ-XXX
- Summary: Describe what you are working on right now.

## Target Files & Symbols
- Mention key files or symbol names in backticks (e.g. `api/gateway.py`, `TokenBucket`).

## Acceptance Criteria / Notes
- Add constraints, edge cases, or API expectations here.
]]

function M.find_active_file(workspace_root)
  workspace_root = workspace_root or client.find_workspace_root()
  if config.options.intent_file then
    local p = config.options.intent_file
    if not p:match("^/") then
      p = workspace_root .. "/" .. p
    end
    if vim.fn.filereadable(p) == 1 then
      return p
    end
  end
  for _, rel in ipairs(config.options.intent_candidates) do
    local candidate = workspace_root .. "/" .. rel
    if vim.fn.filereadable(candidate) == 1 then
      return candidate
    end
  end
  return nil
end

function M.is_intent_file(filepath, workspace_root)
  if not filepath or filepath == "" then
    return false
  end
  workspace_root = workspace_root or client.find_workspace_root()
  local normalized = vim.fn.fnamemodify(filepath, ":p")
  if config.options.intent_file then
    local p = config.options.intent_file
    if not p:match("^/") then
      p = workspace_root .. "/" .. p
    end
    if normalized == vim.fn.fnamemodify(p, ":p") then
      return true
    end
  end
  for _, rel in ipairs(config.options.intent_candidates) do
    if normalized == vim.fn.fnamemodify(workspace_root .. "/" .. rel, ":p") then
      return true
    end
  end
  return false
end

function M.open_task_file(custom_name)
  local workspace_root = client.find_workspace_root()
  local target = nil
  if custom_name and custom_name ~= "" then
    target = custom_name:match("^/") and custom_name or (workspace_root .. "/" .. custom_name)
  else
    target = M.find_active_file(workspace_root)
      or (workspace_root .. "/" .. (config.options.default_task_filename or "TASK.md"))
  end

  local is_new = vim.fn.filereadable(target) == 0
  if is_new then
    local parent = vim.fn.fnamemodify(target, ":h")
    vim.fn.mkdir(parent, "p")
    vim.fn.writefile(vim.split(DEFAULT_TEMPLATE, "\n", { plain = true }), target)
  end

  vim.cmd("botright split " .. vim.fn.fnameescape(target))
  client.ensure_server(function(ok)
    if ok then
      client.send_event("goal.updated", {
        workspace_root = workspace_root,
        file_path = target,
      })
    end
  end)
end

return M
