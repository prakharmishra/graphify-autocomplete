local client = require("graphify_autocomplete.client")
local config = require("graphify_autocomplete.config")
local events = require("graphify_autocomplete.events")
local ghost = require("graphify_autocomplete.ghost_text")
local goal = require("graphify_autocomplete.goal")

local M = {}

local initialized = false

local function wrap_insert_keymap(lhs, action_fn)
  if not lhs or lhs == false or lhs == "" then
    return
  end
  vim.keymap.set("i", lhs, function()
    if ghost.is_visible() then
      events.suppress_for_buf(vim.api.nvim_get_current_buf())
      if action_fn() then
        return ""
      end
    end
    return vim.api.nvim_replace_termcodes(lhs, true, false, true)
  end, { expr = true, silent = true, desc = "Graphify Autocomplete: " .. lhs })
end

local function setup_keymaps()
  local km = config.options.keymaps or {}
  wrap_insert_keymap(km.accept, ghost.accept_all)
  wrap_insert_keymap(km.accept_word, ghost.accept_word)
  wrap_insert_keymap(km.accept_line, ghost.accept_line)
  wrap_insert_keymap(km.dismiss, function()
    ghost.clear()
    client.cancel_active_completion()
    return true
  end)

  if km.trigger and km.trigger ~= "" then
    vim.keymap.set("i", km.trigger, function()
      events.trigger_completion("manual")
    end, { silent = true, desc = "Graphify Autocomplete: manual trigger" })
  end
end

local function setup_commands()
  vim.api.nvim_create_user_command("GraphifyCompleteStart", function()
    client.ensure_server(function(ok, info)
      if ok then
        vim.notify(
          string.format(
            "Graphify server running (%s / %s)",
            tostring(info.provider or "?"),
            tostring(info.model or "?")
          ),
          vim.log.levels.INFO
        )
      else
        vim.notify("Failed to start Graphify server: " .. tostring(info), vim.log.levels.ERROR)
      end
    end)
  end, { desc = "Start or attach to the Graphify Autocomplete background server" })

  vim.api.nvim_create_user_command("GraphifyCompleteStop", function()
    if client.stop_server() then
      vim.notify("Stopped local Graphify Autocomplete server", vim.log.levels.INFO)
    else
      vim.notify("No Neovim-managed Graphify server process is running", vim.log.levels.INFO)
    end
  end, { desc = "Stop the Neovim-managed Graphify Autocomplete server" })

  vim.api.nvim_create_user_command("GraphifyCompleteStatus", function()
    client.health(function(res)
      if not res.ok then
        vim.notify("Graphify server unreachable: " .. tostring(res.error), vim.log.levels.WARN)
        return
      end
      local ws = client.find_workspace_root()
      local winfo = (res.data.workspaces or {})[ws]
      local msg = string.format(
        "Graphify Server v%s | provider=%s model=%s | cache=%s",
        tostring(res.data.version or "?"),
        tostring(res.data.provider or "?"),
        tostring(res.data.model or "?"),
        tostring(res.data.cache_entries or 0)
      )
      if winfo then
        msg = msg
          .. string.format(
            "\nWorkspace: nodes=%s edges=%s docs=%s task=%s",
            tostring(winfo.nodes or 0),
            tostring(winfo.edges or 0),
            tostring(winfo.documents or 0),
            tostring(winfo.intent_file or "none")
          )
        local related = winfo.related_roots or {}
        if #related > 0 then
          local bits = {}
          for _, root in ipairs(related) do
            table.insert(bits, string.format("%s:%s", tostring(root.label or "?"), tostring(root.nodes or 0)))
          end
          msg = msg .. "\nRelated: " .. table.concat(bits, ", ")
        end
      end
      vim.notify(msg, vim.log.levels.INFO)
    end)
  end, { desc = "Show Graphify Autocomplete server and workspace status" })

  vim.api.nvim_create_user_command("GraphifyCompleteEnable", function()
    config.options.enabled = true
    vim.notify("Graphify Autocomplete enabled", vim.log.levels.INFO)
  end, { desc = "Enable Graphify Autocomplete" })

  vim.api.nvim_create_user_command("GraphifyCompleteDisable", function()
    config.options.enabled = false
    ghost.clear()
    client.cancel_active_completion()
    vim.notify("Graphify Autocomplete disabled", vim.log.levels.INFO)
  end, { desc = "Disable Graphify Autocomplete" })

  vim.api.nvim_create_user_command("GraphifyCompleteToggle", function()
    config.options.enabled = not config.options.enabled
    if not config.options.enabled then
      ghost.clear()
      client.cancel_active_completion()
    end
    vim.notify(
      "Graphify Autocomplete " .. (config.options.enabled and "enabled" or "disabled"),
      vim.log.levels.INFO
    )
  end, { desc = "Toggle Graphify Autocomplete" })

  vim.api.nvim_create_user_command("GraphifyCompleteReload", function()
    client.send_event("reload", {}, function(res)
      if res.ok then
        vim.notify("Reloaded Graphify graph & active task context", vim.log.levels.INFO)
      else
        vim.notify("Reload failed: " .. tostring(res.error), vim.log.levels.WARN)
      end
    end)
  end, { desc = "Force reload Graphify artifacts and TASK.md/GOAL.md/SESSION.md" })

  vim.api.nvim_create_user_command("GraphifyCompleteContext", function()
    events.inspect_context_popup()
  end, { desc = "Preview Graphify nodes, docs, and active task sent for the current cursor" })

  local function open_task_cmd(opts)
    goal.open_task_file(opts.args)
  end
  vim.api.nvim_create_user_command("GraphifyTask", open_task_cmd, {
    nargs = "?",
    desc = "Open or create active TASK.md / GOAL.md / SESSION.md for current project",
  })
  vim.api.nvim_create_user_command("GraphifyGoal", open_task_cmd, {
    nargs = "?",
    desc = "Alias for :GraphifyTask",
  })
  vim.api.nvim_create_user_command("GraphifySession", open_task_cmd, {
    nargs = "?",
    desc = "Alias for :GraphifyTask",
  })
end

function M.setup(opts)
  config.setup(opts)
  ghost.setup_highlight()
  setup_keymaps()
  events.setup_autocmds()
  if not initialized then
    setup_commands()
    initialized = true
  end
end

return M
