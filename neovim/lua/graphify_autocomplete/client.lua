local config = require("graphify_autocomplete.config")

local M = {}

local uv = vim.uv or vim.loop

local state = {
  spawned_pid = nil,
  starting = false,
  start_waiters = {},
  active_completion_handle = nil,
  req_counter = 0,
}

local function next_request_id()
  state.req_counter = state.req_counter + 1
  return string.format("nvim-%d-%d", vim.fn.getpid(), state.req_counter)
end

function M.detect_server_dir()
  if config.options.server_path and vim.fn.isdirectory(config.options.server_path) == 1 then
    return config.options.server_path
  end
  local source = debug.getinfo(1, "S").source
  if source:sub(1, 1) == "@" then
    source = source:sub(2)
  end
  -- .../neovim/lua/graphify_autocomplete/client.lua -> repo root/server
  local lua_pkg = vim.fn.fnamemodify(source, ":h")
  local lua_dir = vim.fn.fnamemodify(lua_pkg, ":h")
  local nvim_dir = vim.fn.fnamemodify(lua_dir, ":h")
  local repo_dir = vim.fn.fnamemodify(nvim_dir, ":h")
  local candidate = repo_dir .. "/server"
  if vim.fn.isdirectory(candidate .. "/graphify_autocomplete_server") == 1 then
    return candidate
  end
  return nil
end

function M.find_workspace_root(bufnr)
  bufnr = bufnr or vim.api.nvim_get_current_buf()
  local bufname = vim.api.nvim_buf_get_name(bufnr)
  local start_dir = (bufname ~= "" and vim.fn.fnamemodify(bufname, ":p:h")) or vim.fn.getcwd()

  if vim.fs and vim.fs.find then
    local found = vim.fs.find({ "graphify-out", ".git" }, {
      upward = true,
      path = start_dir,
    })
    if found and found[1] then
      return vim.fn.fnamemodify(found[1], ":h")
    end
  end
  return vim.fn.getcwd()
end

local function http_request(method, path, payload, callback)
  local url = config.options.server_url:gsub("/+$", "") .. path
  local timeout_sec = math.max(1, math.ceil((config.options.request_timeout_ms or 10000) / 1000))
  local args = {
    "curl",
    "-sS",
    "--max-time",
    tostring(timeout_sec),
    "-X",
    method,
    "-H",
    "Content-Type: application/json",
    "-w",
    "\n%{http_code}",
  }

  local encoded = nil
  if payload ~= nil then
    local ok, json_str = pcall(vim.json.encode, payload)
    if not ok then
      vim.schedule(function()
        callback({ ok = false, status = 0, error = "JSON encode failed" })
      end)
      return { cancel = function() end }
    end
    encoded = json_str
    table.insert(args, "--data-binary")
    table.insert(args, "@-")
  end
  table.insert(args, url)

  local cancelled = false
  local handle = nil

  local function parse_and_reply(code, stdout, stderr)
    if cancelled then
      return
    end
    if code ~= 0 then
      callback({
        ok = false,
        status = 0,
        error = (stderr and stderr ~= "" and stderr) or ("curl exited with code " .. tostring(code)),
      })
      return
    end
    local body, status_str = stdout:match("^(.*)\r?\n(%d%d%d)%s*$")
    local status = tonumber(status_str) or 0
    local decoded = nil
    if body and body ~= "" then
      local ok_dec, val = pcall(vim.json.decode, body)
      if ok_dec then
        decoded = val
      end
    end
    if status >= 200 and status < 300 then
      callback({ ok = true, status = status, data = decoded or {} })
    else
      local err_msg = (type(decoded) == "table" and decoded.error) or ("HTTP " .. tostring(status))
      callback({ ok = false, status = status, error = err_msg, data = decoded })
    end
  end

  if vim.system then
    handle = vim.system(args, { stdin = encoded, text = true }, function(res)
      vim.schedule(function()
        parse_and_reply(res.code, res.stdout or "", res.stderr or "")
      end)
    end)
    return {
      cancel = function()
        cancelled = true
        if handle and handle.kill then
          pcall(function()
            handle:kill(15)
          end)
        end
      end,
    }
  end

  -- Fallback for Neovim 0.9 using jobstart
  local stdout_chunks = {}
  local stderr_chunks = {}
  local job_id = vim.fn.jobstart(args, {
    stdout_buffered = true,
    stderr_buffered = true,
    on_stdout = function(_, data)
      if data then
        stdout_chunks = data
      end
    end,
    on_stderr = function(_, data)
      if data then
        stderr_chunks = data
      end
    end,
    on_exit = function(_, code)
      local out = table.concat(stdout_chunks, "\n")
      local err = table.concat(stderr_chunks, "\n")
      parse_and_reply(code, out, err)
    end,
  })
  if job_id > 0 and encoded ~= nil then
    vim.fn.chansend(job_id, encoded)
    vim.fn.chanclose(job_id, "stdin")
  end
  return {
    cancel = function()
      cancelled = true
      if job_id > 0 then
        pcall(vim.fn.jobstop, job_id)
      end
    end,
  }
end

function M.health(callback)
  return http_request("GET", "/v1/health", nil, callback)
end

local function parse_host_port(url)
  local host, port = url:match("^https?://([^:/]+):(%d+)")
  if host and port then
    return host, port
  end
  local host_only = url:match("^https?://([^:/]+)")
  return host_only or "127.0.0.1", "42890"
end

function M.start_server(callback)
  if state.starting then
    if callback then
      table.insert(state.start_waiters, callback)
    end
    return
  end

  local server_dir = M.detect_server_dir()
  if not server_dir then
    if callback then
      callback(false, "Could not locate graphify-autocomplete `server/` directory")
    end
    return
  end

  if vim.fn.executable(config.options.python_cmd) ~= 1 then
    if callback then
      callback(false, "Python executable not found: " .. tostring(config.options.python_cmd))
    end
    return
  end

  state.starting = true
  if callback then
    table.insert(state.start_waiters, callback)
  end

  local host, port = parse_host_port(config.options.server_url)
  local cmd_args = {
    "-m",
    "graphify_autocomplete_server",
    "--host",
    host,
    "--port",
    port,
  }
  if config.options.provider then
    table.insert(cmd_args, "--provider")
    table.insert(cmd_args, config.options.provider)
  end
  if config.options.model then
    table.insert(cmd_args, "--model")
    table.insert(cmd_args, config.options.model)
  end
  if config.options.base_url then
    table.insert(cmd_args, "--base-url")
    table.insert(cmd_args, config.options.base_url)
  end

  local env = vim.fn.environ()
  local existing_py = env.PYTHONPATH or ""
  env.PYTHONPATH = existing_py ~= "" and (server_dir .. ":" .. existing_py) or server_dir

  local env_list = {}
  for k, v in pairs(env) do
    table.insert(env_list, k .. "=" .. v)
  end

  local proc
  proc = uv.spawn(config.options.python_cmd, {
    args = cmd_args,
    cwd = server_dir,
    env = env_list,
    detached = true,
    stdio = { nil, nil, nil },
  }, function()
    state.spawned_pid = nil
  end)

  if not proc then
    state.starting = false
    local waiters = state.start_waiters
    state.start_waiters = {}
    for _, cb in ipairs(waiters) do
      vim.schedule(function()
        cb(false, "Failed to spawn background server")
      end)
    end
    return
  end

  state.spawned_pid = proc:get_pid()
  proc:unref()

  local attempts = 0
  local function poll_ready()
    attempts = attempts + 1
    M.health(function(res)
      if res.ok then
        state.starting = false
        if config.options.notify_on_start then
          vim.notify("Graphify Autocomplete server started", vim.log.levels.INFO)
        end
        local waiters = state.start_waiters
        state.start_waiters = {}
        for _, cb in ipairs(waiters) do
          cb(true, res.data)
        end
      elseif attempts < 20 then
        vim.defer_fn(poll_ready, 150)
      else
        state.starting = false
        local waiters = state.start_waiters
        state.start_waiters = {}
        for _, cb in ipairs(waiters) do
          cb(false, "Server did not become healthy within 3s")
        end
      end
    end)
  end

  vim.defer_fn(poll_ready, 150)
end

function M.ensure_server(callback)
  M.health(function(res)
    if res.ok then
      if callback then
        callback(true, res.data)
      end
      return
    end
    if not config.options.auto_start_server then
      if callback then
        callback(false, res.error)
      end
      return
    end
    M.start_server(callback)
  end)
end

function M.stop_server()
  if state.spawned_pid then
    pcall(uv.kill, state.spawned_pid, "sigterm")
    state.spawned_pid = nil
    return true
  end
  return false
end

function M.cancel_active_completion()
  if state.active_completion_handle then
    state.active_completion_handle.cancel()
    state.active_completion_handle = nil
  end
end

function M.send_event(event_name, opts, callback)
  opts = opts or {}
  local bufnr = opts.bufnr or vim.api.nvim_get_current_buf()
  local payload = {
    event = event_name,
    workspace_root = opts.workspace_root or M.find_workspace_root(bufnr),
    file_path = opts.file_path or vim.api.nvim_buf_get_name(bufnr),
    language = opts.language or vim.bo[bufnr].filetype or "",
    client_name = "neovim",
    data = opts.data or {},
  }
  return http_request("POST", "/v1/events", payload, callback or function() end)
end

function M.request_completion(payload, callback)
  M.cancel_active_completion()
  payload.request_id = payload.request_id or next_request_id()
  payload.client_name = "neovim"
  state.active_completion_handle = http_request("POST", "/v1/complete", payload, function(res)
    state.active_completion_handle = nil
    callback(res, payload.request_id)
  end)
  return payload.request_id
end

function M.inspect_context(payload, callback)
  payload.client_name = "neovim"
  return http_request("POST", "/v1/context", payload, callback)
end

function M.get_spawned_pid()
  return state.spawned_pid
end

return M
