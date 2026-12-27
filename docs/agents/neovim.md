# Neovim plugins and language servers

**Before committing nvim plugin configuration changes**, ask the user to open
nvim and let Lazy sync or update so `lazy-lock.json` stays current.

Add new language servers to both `machines/common.nix` and `vim.lsp.enable` in
`dotfiles/.config/nvim/lua/plugins/lsp.lua`. Neovim does not use Mason.

- [Nix](nix.md) supplies gopls, lua-language-server, pyright and
  typescript-language-server from `machines/common.nix`.
- `hooks/post-upgrade` adds rust-analyzer as a rustup component.
- The project environment supplies ty.

See the [language server design](../specs/2026-12-01-language-servers-design.md).
