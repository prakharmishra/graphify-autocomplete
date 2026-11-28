local M = {}

M.defaults = {
  enabled = true,
  auto_trigger = true,
  debounce_ms = 180,
  multiline = true,
  max_tokens = 128,

  -- Background server settings
  server_url = "http://127.0.0.1:42890",
  auto_start_server = true,
  python_cmd = "python3",
  server_path = nil, -- Auto-detected from sibling `server/` folder when nil
  provider = nil, -- "gemini" | "openai" | "anthropic" | "mock" (nil = server default/env)
  model = nil,
  base_url = nil,
  request_timeout_ms = 10000,
  notify_on_start = false,

  -- Active task / goal / session file
  intent_file = nil,
  default_task_filename = "TASK.md",
  intent_candidates = {
    ".graphify/TASK.md",
    ".graphify/SESSION.md",
    ".graphify/GOAL.md",
    "TASK.md",
    "SESSION.md",
    "GOAL.md",
    "FOCUS.md",
    ".graphify-task.md",
    ".graphify-session.md",
    ".graphify-goal.md",
  },

  -- Buffer filtering
  excluded_filetypes = {
    "TelescopePrompt",
    "neo-tree",
    "NvimTree",
    "lazy",
    "mason",
    "help",
    "qf",
    "gitcommit",
    "graphify_context",
  },
  max_prefix_chars = 6000,
  max_suffix_chars = 2000,

  -- Keymaps (set any key to false/nil to disable)
  keymaps = {
    accept = "<Tab>",
    accept_word = "<C-Right>",
    accept_line = "<M-l>",
    dismiss = "<C-]>",
    trigger = "<M-\\>",
  },

  highlight = {
    link = "Comment",
  },
}

M.options = vim.deepcopy(M.defaults)

function M.setup(opts)
  M.options = vim.tbl_deep_extend("force", vim.deepcopy(M.defaults), opts or {})
  return M.options
end

function M.is_excluded_buffer(bufnr)
  bufnr = bufnr or vim.api.nvim_get_current_buf()
  if not vim.api.nvim_buf_is_valid(bufnr) then
    return true
  end
  local bt = vim.bo[bufnr].buftype
  if bt ~= "" then
    return true
  end
  local ft = vim.bo[bufnr].filetype
  for _, excluded in ipairs(M.options.excluded_filetypes) do
    if ft == excluded then
      return true
    end
  end
  return false
end

return M
