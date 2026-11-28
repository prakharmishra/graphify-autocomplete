if vim.g.loaded_graphify_autocomplete then
  return
end
vim.g.loaded_graphify_autocomplete = true

-- Ensure highlight group exists even before user calls require("graphify_autocomplete").setup()
vim.api.nvim_set_hl(0, "GraphifyGhostText", { link = "Comment", default = true })
