# Language servers: one source per server, from Nix or rustup

## Goal

- Each language server that Neovim uses has one source on each machine (Linux and macOS).
- No language server depends on a Nix store path without a GC root.
- rust-analyzer matches the Rust toolchain of the project.
- A project can give its own version of a server without changes to the Neovim config.

## Problems before this change

- mason.nvim installed lua_ls, pyright, ts_ls, rust_analyzer and gopls into
  `~/.local/share/nvim/mason/bin/`, outside Nix. gopls was also in the Nix profile, so it had two
  sources.
- Mason's rust-analyzer is a standalone release. Its version did not follow the rustc of the
  default toolchain, a project's `rust-toolchain.toml`, or the nixpkgs rustc of the `rust`
  devShell.
- `~/.nix-profile/bin/rust-analyzer` is the rustup proxy. The default toolchain did not have the
  `rust-analyzer` component, so the proxy found itself in PATH and failed with "infinite
  recursion detected".

## Design

### Sources

| Server | Source |
| --- | --- |
| gopls, lua-language-server, pyright, typescript-language-server | `home.packages` in `machines/common.nix` |
| rust-analyzer | the rustup component of the toolchain (the rustup proxy is in the Nix profile) |
| ty | the project environment (for example the project's venv); not installed globally |

The home-manager profile is a GC root for its packages. typescript-language-server from nixpkgs
has a fallback `typescript`; it uses the project's `node_modules/typescript` when one exists.

### rust-analyzer

`hooks/post-upgrade` adds the `rust-analyzer` component to the default toolchain before it runs
`wlr-rustup-gcroots`, so that the store paths of the new component get roots. It names the
toolchain, because a `rust-toolchain.toml` in the current directory changes the active toolchain.
`rustup update` keeps installed components.

A project that pins a toolchain lists the component in its `rust-toolchain.toml`:

```toml
[toolchain]
channel = "1.82.0"
components = ["rust-analyzer"]
```

Without the component, the proxy finds itself in PATH and fails with "infinite recursion
detected". Toolchains older than 1.64 have no `rust-analyzer` component; such a project needs a
rust-analyzer from its own environment.

In the `rust` devShell (`nix develop --impure ~/.wlrenv#rust`), nixpkgs' rust-analyzer comes first
in PATH and matches the devShell's rustc.

### Neovim

`lua/plugins/lsp.lua` has no Mason plugins. It enables the servers with `vim.lsp.enable`, and Neovim
runs the first binary in PATH. Neovim does not start a server that is not in PATH. To use a
project's version of a server, start Neovim in the project environment (a devShell, direnv, or an
activated venv).

## Alternatives not used

- **nixpkgs rust-analyzer in the profile.** One version for all projects, which can differ from
  the project's toolchain. It also has the same name as the rustup proxy in the profile.
- **Detection in the Neovim config** (look for a project flake or `node_modules/.bin`). More config
  to maintain; PATH already does this when Neovim starts in the project environment.
- **Keep Mason for manual use.** Two possible sources for a server again.

## Migration

After the rebuild and the first Neovim start with the new config, Lazy removes the Mason plugins
on its next clean. Mason's install directory `~/.local/share/nvim/mason/` is no longer in Neovim's
PATH; delete it by hand.
