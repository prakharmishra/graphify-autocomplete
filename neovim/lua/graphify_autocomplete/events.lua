local client = require("graphify_autocomplete.client")
local config = require("graphify_autocomplete.config")
local ghost = require("graphify_autocomplete.ghost_text")
local goal = require("graphify_autocomplete.goal")

local M = {}

local uv = vim.uv or vim.loop
local augroup = vim.api.nvim_create_augroup("GraphifyAutocomplete", { clear = true })

local debounce_timer = nil
local server_boot_attempted = false
local suppress_until_tick = nil

function M.suppress_for_buf(bufnr)
  if vim.api.nvim_buf_is_valid(bufnr) then
    suppress_until_tick = vim.api.nvim_buf_get_changedtick(bufnr) + 1
  end
end

local function extract_buffer_context(bufnr)
  local pos = vim.api.nvim_win_get_cursor(0)
  local row = pos[1] - 1 -- 0-based
  local col = pos[2] -- 0-based byte offset

  local total_lines = vim.api.nvim_buf_line_count(bufnr)
  local lines = vim.api.nvim_buf_get_lines(bufnr, 0, total_lines, false)

  local cur_line = lines[row + 1] or ""
  local prefix_lines = {}
  for i = 1, row do
    table.insert(prefix_lines, lines[i])
  end
  table.insert(prefix_lines, cur_line:sub(1, col))

  local suffix_lines = { cur_line:sub(col + 1) }
  for i = row + 2, total_lines do
    table.insert(suffix_lines, lines[i])
  end

  local prefix = table.concat(prefix_lines, "\n")
  local suffix = table.concat(suffix_lines, "\n")

  local max_p = config.options.max_prefix_chars or 6000
  if #prefix > max_p then
    prefix = prefix:sub(#prefix - max_p + 1)
  end
  local max_s = config.options.max_suffix_chars or 2000
  if #suffix > max_s then
    suffix = suffix:sub(1, max_s)
  end

  return {
    row = row,
    col = col,
    line = pos[1],
    prefix = prefix,
    suffix = suffix,
    changedtick = vim.api.nvim_buf_get_changedtick(bufnr),
  }
end

function M.trigger_completion(trigger_mode)
  if not config.options.enabled then
    return
  end
  local bufnr = vim.api.nvim_get_current_buf()
  if config.is_excluded_buffer(bufnr) then
    return
  end
  local mode = vim.api.nvim_get_mode().mode
  if not mode:match("^i") then
    return
  end

  local ctx = extract_buffer_context(bufnr)
  local workspace_root = client.find_workspace_root(bufnr)
  local file_path = vim.api.nvim_buf_get_name(bufnr)
  local filetype = vim.bo[bufnr].filetype or ""

  client.ensure_server(function(ok)
    if not ok then
      return
    end
    if not vim.api.nvim_buf_is_valid(bufnr) or vim.api.nvim_get_current_buf() ~= bufnr then
      return
    end
    if vim.api.nvim_buf_get_changedtick(bufnr) ~= ctx.changedtick then
      return
    end

    local payload = {
      workspace_root = workspace_root,
      file_path = file_path,
      language = filetype,
      prefix = ctx.prefix,
      suffix = ctx.suffix,
      cursor = { line = ctx.line, col = ctx.col },
      trigger = trigger_mode or "auto",
      max_tokens = config.options.max_tokens,
      multiline = config.options.multiline,
      intent_file = config.options.intent_file,
    }

    client.request_completion(payload, function(res)
      if not res.ok or not res.data then
        return
      end
      if res.data.cancelled then
        return
      end
      local text = res.data.completion
      if not text or text == "" then
        return
      end
      if not vim.api.nvim_buf_is_valid(bufnr) or vim.api.nvim_get_current_buf() ~= bufnr then
        return
      end
      if not vim.api.nvim_get_mode().mode:match("^i") then
        return
      end
      if vim.api.nvim_buf_get_changedtick(bufnr) ~= ctx.changedtick then
        return
      end
      ghost.show(bufnr, ctx.row, ctx.col, text)
    end)
  end)
end

local function stop_debounce()
  if debounce_timer then
    debounce_timer:stop()
    debounce_timer:close()
    debounce_timer = nil
  end
end

local function schedule_completion()
  stop_debounce()
  if not config.options.enabled or not config.options.auto_trigger then
    return
  end
  local delay = math.max(40, config.options.debounce_ms or 180)
  debounce_timer = uv.new_timer()
  debounce_timer:start(
    delay,
    0,
    vim.schedule_wrap(function()
      stop_debounce()
      M.trigger_completion("auto")
    end)
  )
end

function M.inspect_context_popup()
  local bufnr = vim.api.nvim_get_current_buf()
  local ctx = extract_buffer_context(bufnr)
  local workspace_root = client.find_workspace_root(bufnr)
  local file_path = vim.api.nvim_buf_get_name(bufnr)

  client.ensure_server(function(ok, err)
    if not ok then
      vim.notify("Graphify server unavailable: " .. tostring(err), vim.log.levels.WARN)
      return
    end
    client.inspect_context({
      workspace_root = workspace_root,
      file_path = file_path,
      language = vim.bo[bufnr].filetype or "",
      prefix = ctx.prefix,
      suffix = ctx.suffix,
      cursor = { line = ctx.line, col = ctx.col },
      intent_file = config.options.intent_file,
    }, function(res)
      if not res.ok or not res.data then
        vim.notify("Context inspection failed: " .. tostring(res.error), vim.log.levels.ERROR)
        return
      end
      local d = res.data
      local lines = {
        "# Graphify Autocomplete Context",
        "",
        "- Workspace: " .. tostring(d.workspace_root),
        "- Graphify available: " .. tostring(d.graphify and d.graphify.available),
        "- Nodes: " .. tostring(d.graphify and d.graphify.node_count or 0)
          .. " | Edges: " .. tostring(d.graphify and d.graphify.edge_count or 0)
          .. " | Docs: " .. tostring(d.graphify and d.graphify.document_count or 0),
        "- Active task/goal file: " .. tostring(d.intent and d.intent.file_path or "(none)"),
        "",
      }
      if d.intent and d.intent.rendered_text and d.intent.rendered_text ~= "" then
        table.insert(lines, "## Active Task / Goal")
        for _, l in ipairs(vim.split(d.intent.rendered_text, "\n", { plain = true })) do
          table.insert(lines, l)
        end
        table.insert(lines, "")
      end
      if d.related_roots and #d.related_roots > 0 then
        table.insert(lines, "## Related Project Graphs")
        for _, root in ipairs(d.related_roots) do
          table.insert(
            lines,
            string.format(
              "- %s (%s): available=%s nodes=%s",
              tostring(root.label),
              tostring(root.path),
              tostring(root.graphify_available),
              tostring(root.nodes or 0)
            )
          )
        end
        table.insert(lines, "")
      end
      if d.retrieved_graph and d.retrieved_graph.rendered_text then
        table.insert(lines, "## Retrieved Graph Context")
        for _, l in ipairs(vim.split(d.retrieved_graph.rendered_text, "\n", { plain = true })) do
          table.insert(lines, l)
        end
        table.insert(lines, "")
      end
      if d.retrieved_related and d.retrieved_related.rendered_text and d.retrieved_related.rendered_text ~= "" then
        table.insert(lines, "## Retrieved Related Context")
        for _, l in ipairs(vim.split(d.retrieved_related.rendered_text, "\n", { plain = true })) do
          table.insert(lines, l)
        end
      end

      vim.cmd("botright new")
      local out_buf = vim.api.nvim_get_current_buf()
      vim.bo[out_buf].buftype = "nofile"
      vim.bo[out_buf].bufhidden = "wipe"
      vim.bo[out_buf].swapfile = false
      vim.bo[out_buf].filetype = "markdown"
      vim.api.nvim_buf_set_lines(out_buf, 0, -1, false, lines)
      vim.bo[out_buf].modifiable = false
    end)
  end)
end

function M.setup_autocmds()
  vim.api.nvim_clear_autocmds({ group = augroup })

  vim.api.nvim_create_autocmd("BufEnter", {
    group = augroup,
    callback = function(args)
      if not config.options.enabled or config.is_excluded_buffer(args.buf) then
        return
      end
      local ws = client.find_workspace_root(args.buf)
      if not server_boot_attempted then
        server_boot_attempted = true
        client.ensure_server(function(ok)
          if ok then
            client.send_event("buffer.focus", { bufnr = args.buf, workspace_root = ws })
          end
        end)
      else
        client.send_event("buffer.focus", { bufnr = args.buf, workspace_root = ws })
      end
    end,
  })

  vim.api.nvim_create_autocmd("TextChangedI", {
    group = augroup,
    callback = function(args)
      local tick = vim.api.nvim_buf_get_changedtick(args.buf)
      if suppress_until_tick and tick <= suppress_until_tick then
        suppress_until_tick = nil
        return
      end
      ghost.clear(args.buf)
      client.cancel_active_completion()
      schedule_completion()
    end,
  })

  vim.api.nvim_create_autocmd("CursorMovedI", {
    group = augroup,
    callback = function(args)
      if not ghost.is_visible(args.buf) then
        return
      end
      local cur = ghost.current()
      local pos = vim.api.nvim_win_get_cursor(0)
      if (pos[1] - 1) ~= cur.row or pos[2] ~= cur.col then
        ghost.clear(args.buf)
      end
    end,
  })

  vim.api.nvim_create_autocmd("InsertLeave", {
    group = augroup,
    callback = function(args)
      stop_debounce()
      client.cancel_active_completion()
      ghost.clear(args.buf)
    end,
  })

  vim.api.nvim_create_autocmd("BufWritePost", {
    group = augroup,
    callback = function(args)
      local file = vim.api.nvim_buf_get_name(args.buf)
      local ws = client.find_workspace_root(args.buf)
      if goal.is_intent_file(file, ws) then
        client.send_event("goal.updated", {
          bufnr = args.buf,
          workspace_root = ws,
          file_path = file,
        })
      elseif not config.is_excluded_buffer(args.buf) then
        client.send_event("buffer.save", {
          bufnr = args.buf,
          workspace_root = ws,
          file_path = file,
        })
      end
    end,
  })

  vim.api.nvim_create_autocmd({ "FocusGained", "DirChanged" }, {
    group = augroup,
    callback = function()
      if not config.options.enabled then
        return
      end
      local bufnr = vim.api.nvim_get_current_buf()
      local ws = client.find_workspace_root(bufnr)
      client.send_event("git.changed", { bufnr = bufnr, workspace_root = ws })
    end,
  })
end

return M
