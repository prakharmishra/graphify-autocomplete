local config = require("graphify_autocomplete.config")

local M = {}

local ns_id = vim.api.nvim_create_namespace("graphify_autocomplete_ghost")
local hl_group = "GraphifyGhostText"

local state = {
  bufnr = nil,
  extmark_id = nil,
  row = nil, -- 0-based
  col = nil, -- 0-based byte col
  text = nil,
  changedtick = nil,
}

function M.setup_highlight()
  local link = (config.options.highlight and config.options.highlight.link) or "Comment"
  vim.api.nvim_set_hl(0, hl_group, { link = link, default = true })
end

function M.clear(bufnr)
  local target_buf = bufnr or state.bufnr
  if target_buf and vim.api.nvim_buf_is_valid(target_buf) then
    vim.api.nvim_buf_clear_namespace(target_buf, ns_id, 0, -1)
  end
  state.bufnr = nil
  state.extmark_id = nil
  state.row = nil
  state.col = nil
  state.text = nil
  state.changedtick = nil
end

function M.is_visible(bufnr)
  bufnr = bufnr or vim.api.nvim_get_current_buf()
  return state.bufnr == bufnr and state.text ~= nil and state.text ~= ""
end

function M.current()
  return state
end

function M.show(bufnr, row, col, text)
  M.clear(bufnr)
  if not text or text == "" or not vim.api.nvim_buf_is_valid(bufnr) then
    return
  end

  local lines = vim.split(text, "\n", { plain = true })
  local first_line = lines[1] or ""
  local virt_lines = {}
  for i = 2, #lines do
    table.insert(virt_lines, { { lines[i], hl_group } })
  end

  local opts = {
    id = 1,
    virt_text_win_col = nil,
  }

  if first_line ~= "" then
    opts.virt_text = { { first_line, hl_group } }
    if vim.fn.has("nvim-0.10") == 1 then
      opts.virt_text_pos = "inline"
    else
      opts.virt_text_pos = "eol"
    end
  end

  if #virt_lines > 0 then
    opts.virt_lines = virt_lines
  end

  local ok, mark_id = pcall(vim.api.nvim_buf_set_extmark, bufnr, ns_id, row, col, opts)
  if ok then
    state.bufnr = bufnr
    state.extmark_id = mark_id
    state.row = row
    state.col = col
    state.text = text
    state.changedtick = vim.api.nvim_buf_get_changedtick(bufnr)
  end
end

local function insert_text(bufnr, row, col, chunk)
  local chunk_lines = vim.split(chunk, "\n", { plain = true })
  vim.api.nvim_buf_set_text(bufnr, row, col, row, col, chunk_lines)
  local new_row = row + #chunk_lines - 1
  local new_col
  if #chunk_lines == 1 then
    new_col = col + #chunk_lines[1]
  else
    new_col = #chunk_lines[#chunk_lines]
  end
  vim.api.nvim_win_set_cursor(0, { new_row + 1, new_col })
  return new_row, new_col
end

function M.accept_all()
  local bufnr = vim.api.nvim_get_current_buf()
  if not M.is_visible(bufnr) then
    return false
  end
  local text = state.text
  local row = state.row
  local col = state.col
  M.clear(bufnr)
  vim.schedule(function()
    if vim.api.nvim_buf_is_valid(bufnr) then
      insert_text(bufnr, row, col, text)
    end
  end)
  return true
end

function M.accept_word()
  local bufnr = vim.api.nvim_get_current_buf()
  if not M.is_visible(bufnr) then
    return false
  end
  local full = state.text
  local row = state.row
  local col = state.col

  -- Match leading whitespace + next word/identifier or single newline
  local chunk = full:match("^%s*[%w_]+") or full:match("^[^\n]") or full
  local remainder = full:sub(#chunk + 1)
  M.clear(bufnr)

  vim.schedule(function()
    if not vim.api.nvim_buf_is_valid(bufnr) then
      return
    end
    local new_row, new_col = insert_text(bufnr, row, col, chunk)
    if remainder ~= "" then
      M.show(bufnr, new_row, new_col, remainder)
    end
  end)
  return true
end

function M.accept_line()
  local bufnr = vim.api.nvim_get_current_buf()
  if not M.is_visible(bufnr) then
    return false
  end
  local full = state.text
  local row = state.row
  local col = state.col

  local nl = full:find("\n", 1, true)
  local chunk
  local remainder
  if nl then
    chunk = full:sub(1, nl)
    remainder = full:sub(nl + 1)
  else
    chunk = full
    remainder = ""
  end

  M.clear(bufnr)
  vim.schedule(function()
    if not vim.api.nvim_buf_is_valid(bufnr) then
      return
    end
    local new_row, new_col = insert_text(bufnr, row, col, chunk)
    if remainder ~= "" then
      M.show(bufnr, new_row, new_col, remainder)
    end
  end)
  return true
end

return M
