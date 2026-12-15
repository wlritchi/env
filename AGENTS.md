# .wlrenv Guidelines

## Repository Overview
This repository contains dotfiles, shell scripts, and utility functions for Linux/Unix environments. It provides a consistent shell experience across multiple machines with smart handling of platform differences.

## Core Commands
- Sync dotfiles: `wlr-sync-dotfiles`
- Update: `wlr-update` (a timer runs `wlr-update --auto` every hour; see below)
- Message formatting: `wlr-err`, `wlr-warn`, `wlr-ask`, `wlr-good`
- tmux helpers: `wlr-tmux-attach`, `wlr-ensure-tmux-running`, `wlr-tmux-window`, `wlr-tmux-env`, `wlr-tmux-pane-history`, `wlr-open-tmux-sessions`

## Key Environment Scripts
- `bootstrap.sh`: Initial setup script
- `env.bash`: Main environment setup script
- `env`: Environment variables file
- `xonshrc.py`: Configuration for xonsh shell

## Module Organization
- Git utilities: `bin/git/` and aliases in `bin/aliases/`
- Cryptography: `bin/crypto/` (JWT tools)
- SSH/Mosh: `bin/ssh/`
- Kubernetes: `bin/k8s/`
- Display servers: `bin/wayland/`, `bin/xorg/`
- Command wrappers: `bin/shims/`
- Web services: `bin/webservice/`
- Third-party tools: `bin/vendor/`

## Coding Style
- Shell scripts should use `#!/usr/bin/env bash`
- Always include `set -euo pipefail` in bash scripts
- Use 4-space indentation
- Descriptive function and variable names
- Functions should be lowercase with underscores
- Error handling with informative messages (see `wlr-err`, `wlr-warn`, `wlr-ask`)
- Platform compatibility: Support GNU/Linux and BSD/macOS (see stat command usage)
- Document dependencies at the top of scripts
- Use relative paths from $WLR_ENV_PATH when possible
- Feature detection with fallbacks for cross-platform compatibility

## Repository Structure
- `bin/`: Utility scripts and commands, organized by functionality
- `assets/`: Media files (sounds, images)
- `dotfiles/`: Configuration files to be symlinked to home directory
  - `dotfiles/host/$HOSTNAME/...` and `dotfiles/uname/$(uname)/...` provide platform- or host-specific base files (or symlinks) that are only synced on matching machines. Base-file priority is host > uname > global; private (`~/.wlrenv-private/dotfiles/`) shadows public within each scope.
  - Use scoped dotfiles for files that should only exist on certain machines (e.g. macOS-only paths). Use `patches/` to override the *content* of an already-included file.
  - Relative symlinks between files inside `dotfiles/` (e.g. `dotfiles/.claude/CLAUDE.md -> ../.agents/AGENTS.md`) inherit the canonical target's base-file resolution and patches, sharing its rendered file unless the alias has patches of its own.
  - Patched files are rendered to `rendered/$path` (public or private repo) with a pristine copy at `rendered/$path.reference`, then symlinked from `$HOME`. If a program edits the rendered file, `wlr-sync-dotfiles` diffs against the reference and asks before overwriting.
  - `wlr-reconcile-dotfiles` (`src/wlrenv/reconcile_dotfiles.py`, spec `docs/specs/2026-10-03-dotfile-drift-reconciliation.md`) folds live drift (including detached regular files) back into the repos. It runs pre-commit hooks on live content via a borrowed tracked base file (journaled and locked in `~/.local/state/wlrenv/reconcile-borrow/`), walks hunks `git add -p` style into public/private base or patch layers, re-renders/re-links, and offers to commit. `--check` reports only. `wlr-update` runs it before pulling and rebases local commits onto upstream.
  - `wlr-sync-dotfiles --resolve [PATH...]` prints each file's base, alias target, and patch layers so layering logic lives only in the sync script.
- `patches/`: Patches layered onto dotfiles: `patches/global/`, `patches/uname/$(uname)/`, `patches/host/$HOSTNAME/` (applied in that order; private repo patches after public ones). `global` mainly serves the private overlay, which cannot edit a public base file directly.
  - The `verify-patches` pre-commit hook (`bin/meta/wlr-verify-patches`) renders every patched file for every host x uname combination across public and private repos using `wlr-sync-dotfiles --resolve`. Put the host's OS in `patches/host/$HOSTNAME/.uname` (e.g. `Linux`) to skip impossible combinations; unpinned hosts check every uname.
  - The `sync-dotfiles` hook (`bin/meta/wlr-sync-dotfiles-hook`) runs `wlr-sync-dotfiles` on post-commit, post-merge, post-rewrite, and post-checkout in the main checkout (skipping linked worktrees, other clones, and mid-rebase commits). It cannot prompt, so drifted renders and links to external files fail with a reminder to run `wlr-sync-dotfiles` by hand; dangling links, identical-content targets, base files, and unedited renders update automatically (removing now-unused renders). After changing `default_install_hook_types`, run `prek install`.
- `rust-utils/`: Standalone Rust utilities (see rust-utils/README.md for details)
  - Built via Nix derivations in `machines/pkgs/` and installed to `~/.nix-profile/bin/` on `wlr-update` (`hooks/post-upgrade` → `wlr-nix-rebuild`).
  - For development: run `cargo build` inside the `rust` devShell (`nix develop --impure ~/.wlrenv#rust`). Cargo pre-commit hooks (`bin/cargo-pre-commit-wrapper.sh`) use that shell, GC-rooted at `~/.local/state/wlrenv/rust-dev-shell`.
- rustup toolchains: Nix rustup patches toolchains with unrooted store paths, so GC breaks linking. `bin/meta/wlr-rustup-gcroots` (run from `hooks/post-upgrade`) roots them in `~/.local/state/wlrenv/rustup-gcroots/`, updates linker wrappers, and reports broken toolchains (`--check` reports only).
- Language servers (spec `docs/specs/2026-12-01-language-servers-design.md`): Neovim does not use Mason. gopls, lua-language-server, pyright, and typescript-language-server come from `machines/common.nix`; rust-analyzer is a rustup component added by `hooks/post-upgrade`; ty comes from the project env. Add new servers to both `common.nix` and `vim.lsp.enable` in `dotfiles/.config/nvim/lua/plugins/lsp.lua`.
- Git signature verification: `config/git/common` sets `gpg.ssh.program = wlr-git-ssh-verify` and `gpg.program = wlr-git-gpg-verify`. The Nix profile provides caching versions (`rust-utils/git-verify-cache`); the `bin/git/` scripts are fallbacks. Signing goes through `wlr-git-ssh-sign` (`bin/git/`) → `lib/git-ssh-sign.py`. Do not name a Nix-provided binary `wlr-git-ssh-sign`: the cache execs that name for signing, so it would call itself.
- `pass-fwd` (`src/wlrenv/pass_fwd/`, spec `docs/specs/2026-10-09-pass-forwarding-design.md`) lets remote `pass` decrypt with the local YubiKey via a per-host socket forwarded by `sshx`, showing a pinentry confirm dialog with the entry name before forwarding card-key requests to gpg-agent's extra socket. `hooks/post-upgrade` builds `~/.gnupg-fwd` (`bin/meta/wlr-pass-fwd-home`) from private overlay `config/pass-fwd/`. After key changes (expiry extension or `secwrap rotate-meta`), run `wlr-pass-fwd export-keys` and commit the private overlay.

## Nix Integration
This repository uses Nix Flakes with home-manager for declarative package and environment management:
- **Flake configuration**: `flake.nix` defines `homeConfigurations.default` using impure evaluation for `NIX_SYSTEM`, `NIX_HOSTNAME`, and `USER`
- **Package declarations**: `machines/common.nix` (common), `machines/pkgs/` (local derivations), `machines/linux.nix` & `machines/darwin.nix` (OS-specific), `machines/hosts/{hostname}.nix` (host-specific, loaded if present)
- **Apply changes**: `wlr-nix-rebuild` (passes `--impure` and exports `NIX_HOSTNAME`); `wlr-nix-hm SUBCOMMAND [ARG]...` runs other home-manager subcommands (shared `lib/nix-flake.bash`). Override `NIX_SYSTEM` for cross-platform QA.
- **Update dependencies**: `wlr-update-locks` updates `flake.lock`, other lockfiles, and exact uv tool pins in `machines/uv-tools.nix` (`NAME==X.Y.Z` or `git+https://github.com/OWNER/REPO@PREFIXX.Y.Z`; `uv tool install` never upgrades within a range, so pin exact versions).
- **Nix profile**: `~/.nix-profile/bin` is added to PATH in `env.bash` ahead of `~/.local/bin`
- **Special integrations**: Uses krew2nix for declarative kubectl plugin management
- **Claude Code**: Patched `claude`, `ccpatch`, and `cc-openai-proxy` come from the `ccpatch` flake input (`github:wlritchi/ccpatch`) via `programs.ccpatch.enable` in `machines/common.nix`. Update via `nix flake update ccpatch && wlr-nix-rebuild`.
- **subspace server**: `machines/subspace-server.nix` runs a local [subspace](https://github.com/wlritchi/subspace) server (off by default; enable via `custom.subspace-server.enable = true`). Sets `GITHUB_TOKEN` from `gh auth token` unless `environmentFile` sets it or `githubTokenFromGh` is off. `wlr-update-locks` moves the pinned release tag. With no URL setting, relays (plugin 1.3.0+) connect to `ws://127.0.0.1:8137` using `$SUBSPACE_DATA_DIR/token` (default `$XDG_DATA_HOME/subspace/token`). Remote servers use `server_url`/`SUBSPACE_WS_URL` + `token`/`SUBSPACE_TOKEN` (`/plugin configure subspace@subspace`). `NOTIFICATIONS_*` and `~/.claude/notifications/token` are deprecated; `subspace-migrate-from-notifications` migrates old data.
- **Codex defaults**: On machines with Codex, `hooks/post-upgrade` runs `wlr-codex-defaults` after installing wlrenv. It syncs the top-level scalar keys in `config/codex/defaults.toml` (including `approvals_reviewer = "auto_review"` for Approve for me) into `${CODEX_HOME:-~/.codex}/config.toml`. Removing a key stops managing it. Keep the live file out of `dotfiles/` because Codex writes local trust, plugin, and hook state there.
- **agy defaults**: On machines with agy, `hooks/post-upgrade` runs `wlr-agy-defaults`, which merges `config/agy/settings.json` (e.g. `mcp(subspace_subspace/*)` in `permissions.allow`, so unattended sessions can use subspace) into `~/.gemini/antigravity-cli/settings.json`. Objects merge by key, lists get missing items appended, and other values are replaced; removing an item stops managing it but does not delete it. agy replaces this file (a symlink becomes a regular file) and writes `trustedWorkspaces` and allowed rules there, so it cannot be a dotfile. Check with the `CLI settings initialized: permissions=` line in `~/.gemini/antigravity-cli/cli.log`.
- **Subspace plugins** are configured for Claude Code in `dotfiles/.claude/settings.json`. For Antigravity CLI and Codex, `wlr-update-locks` tracks the separate `plugin-v` tags. Home Manager links the marketplace under `~/.config/wlrenv/subspace-plugin/`. After a rebuild, `hooks/post-upgrade` runs `wlr-subspace-plugins` for installed CLIs. Run it by hand after adding a CLI. Review the three Codex hooks once in `/hooks`. For remote servers, both CLIs read `~/.config/subspace/config.toml` and a private `token` file next to it.
- **Hyperspace launcher**: `machines/hyperspace-launcher.nix` runs `hyperspace launcher --stay` (off by default; `custom.hyperspace-launcher.enable = true`). Client is a `client-vX.Y.Z` uv tool (with the `codex` extra) in `machines/uv-tools.nix` (`~/.local/bin/hyperspace`). Put Claude Code session flags in `launcher_claude_args` in `config.toml` (also read by `launch`/`attach`); end with `--permission-mode auto` (last option must not take a list). Pass relay env via `launcher_env`/`launcher_secret_env` (`hyperspace secret set NAME`) or plugin options. Uses `KillMode=process` (launchd: `AbandonProcessGroup`) because `claude --bg` can spawn the daemon as a child.
- **Hyperspace server**: `machines/hyperspace-server.nix` runs a local [hyperspace](https://github.com/wlritchi/hyperspace) server on `127.0.0.1:8139` (off by default; `custom.hyperspace-server.enable = true`). `~/.local/share/hyperspace` is the only copy of backed-up sessions. `wlr-update-locks` moves the server release tag. First start writes a workstation token to `tokenFile` (`~/.config/hyperspace/local-token`); client `config.toml` still sets `url` and `token_file`. With `wakeTokenFile`, it also creates a `wake` credential for a subspace webhook (`http://127.0.0.1:8139/v1/wake/{harness}`; subspace fills in the session's harness). Replace credentials via `hyperspace-revoke-credential`, delete the token file, and restart.
- **YubiKey desktop**: `machines/yubikey-desktop.nix` (Linux, off by default; enabled on amygdalin, manzanate) runs the local `ssh-agent` (`$XDG_RUNTIME_DIR/ssh-agent`), the forwarding `ssh-agent-fwd` (wayprompt confirmation per use; forwarded by `sshx`), and `pass-fwd`. `wlr-ssh-add` loads keys into both with one prompt. Sets `SSH_AUTH_SOCK` (`wlr-fwd` link) and `SSH_ASKPASS` in environment.d only (never in shell init, so ssh sessions keep forwarded agents), and writes `~/.gnupg/gpg-agent.conf` using Nix `pinentry-wayprompt` (reloads gpg-agent on change; remove an older file before first rebuild). nixpkgs removed wayprompt, so the `wayprompt` flake input (LordMZTE's fork) provides it, with an aarch64 patch in `machines/pkgs/` that `flake.nix` applies. `sshKeyLifetime` bounds key lifetime; re-login after first rebuild.
- **Agent selection** (spec `docs/specs/2026-11-29-agent-selection-design.md`): tmux panes and services use fixed sockets in `$XDG_RUNTIME_DIR/wlr-fwd/`, pointed by `bin/ssh/wlr-fwd` at the user's active machine (via tmux hooks in `dotfiles/.tmux.conf` and `sshx`). `sshx [options] [--] HOST COMMAND...` wraps remote commands, so `hyperspace attach` with `[attach] ssh = "sshx"` (client 0.19.0+) selects the attaching client. Claude Code SessionStart hook `wlr-fwd claude-session-start` points background sessions at `wlr-fwd`, `wlr-sk-helper`, and environment.d `SSH_ASKPASS`. `wlr-fwd session-start` holds host tmux focus events until local input. Always start tmux via `wlr-tmux-attach` or `wlr-ensure-tmux-running`. `wlr-fwd kind` prints `local`/`remote`/`none`; `$XDG_RUNTIME_DIR/wlr-fwd/selected` holds the selected PID; `~/.local/state/wlrenv/wlr-fwd.log` logs every selection and hold (check there first when prompts appear on the wrong machine).
- **SSH identity order** (spec `docs/specs/2026-11-29-ssh-identity-order-design.md`): `custom.ssh-identities.order` (`machines/ssh-identities.nix`, set per host in private overlay) writes preferred YubiKey order to `~/.config/wlrenv/ssh-identities`. `wlr-fwd` points `~/.ssh/wlr-fwd/identity-{1..4}` (and `.pub`) at the selected client's keys (`sshx` sends `WLR_FWD_IDENTITIES`; remote slots have `.pub` only). `config/git/common` sets `user.signingKey` to slot 1 (`~/.gitconfig` overrides it). Host-specific ssh config goes in a private overlay `.ssh/config` patch or `~/.ssh/config.d/`.
- **tmux on first use** (spec `docs/specs/2026-11-29-tmux-first-use-design.md`): `dotfiles/.tmux.conf` runs `bin/tmux/wlr-tmux-on-start` once per server: loads `env.bash` (`WLR_ENV_ONLY=1`), repairs torn pane-contents (`wlr-tmux-repair-pane-contents`), runs resurrect restore (continuum restore is off), and sets `@wlr-ready` (logged to `~/.local/state/wlrenv/tmux-on-start.log`). Only the socket named `default` loads plugins, runs on-start, and runs `wlr-fwd` hooks; `-L`/`-S` servers get settings and keys only (test: `test_named_server_does_not_restore_or_select`). Wait for `@wlr-ready` with `wlr_tmux_wait_ready` (`lib/wlr-tmux.bash`); reuse windows with `wlr-tmux-window`. Host vars (`wlr_tmux_host_vars`) enter tmux from niri; xonsh (`on_precommand`) and Claude Code Bash (`lib/wlr-tmux-env.bash` via SessionStart) refresh them at most once a minute.
- **Background updates** (spec `docs/specs/2026-12-06-background-updates-design.md`): shell startup never updates. `machines/wlr-update.nix` (on by default; disable via `custom.wlr-update.enable = false`) runs `bin/meta/wlr-update-service` hourly (`WLR_ENV_ONLY=1`, `wlr-update --auto`). Auto runs never prompt, sign, or sudo; deferred items (drift, rebases, sync decisions, `darwin-rebuild`) go to `~/.local/state/wlrenv/update/pending` (log: `auto.log`), shown as `[wlr-update]` in prompts/tmux and resolved by interactive `wlr-update` (`--status` lists them). Hooks defer via `$WLR_UPDATE_DEFER_FILE` when `WLR_UPDATE_AUTO` is set, and re-run whenever checkouts differ from `applied`. Keep Nix store paths out of the unit/agent so `home-manager switch` does not restart it mid-switch.
- **Service environment** (spec `docs/specs/2026-12-06-service-environment-design.md`): on Linux, user services get `PATH` from environment.d (`machines/service-env.nix`; private overlay extends via `custom.service-env.path`). Nothing imports shell `PATH` into the user manager. `env.bash` pushes only host vars into tmux (`wlr_push_tmux_host_env`). Autorun starts niri via `wlr-niri-session` (shadowed as `niri-session`, importing only logind vars), and a drop-in runs `wlr-niri-exec` (`wlr_canonical_env --login`) so the desktop gets the full login env while the manager does not. `WLR_FIRST_SHELL` is set only in `~/.initial-session` to exec `autorun/$HOSTNAME`. Reload environment.d changes with `systemctl --user daemon-reload`.
- **niri-spacer**: `machines/niri-spacer.nix` (Linux, off by default; `custom.niri-spacer.enable = true` on amygdalin); niri config starts it only if on PATH.
- **LibreWolf**: `machines/librewolf.nix` manages profile, prefs, and extensions (Linux: off by default, uses distro package). Distro LibreWolf only reads `/etc/librewolf/policies/policies.json`, so rebuild merges policies into `~/.librewolf/policies/policies.json` (`machines/librewolf-extension.nix`) and reminds you to run `sudo ln -sf ~/.librewolf/policies/policies.json /etc/librewolf/policies/policies.json` once. LibreWolf 161 uses `~/.config/librewolf/librewolf` if `~/.librewolf/profiles.ini` is missing.
- **Local input overrides**: `wlr-nix-rebuild --override-input ccpatch git+file:///home/me/ccpatch` overrides one run; persist in `~/.config/wlrenv/nix-input-overrides` (`INPUT=FLAKEREF` per line). Use `git+file://` (not `path:`) so `.gitignore` and fsmonitor work.

### macOS: nix-darwin and Homebrew
On macOS, `wlr-nix-rebuild` also runs nix-darwin (`darwin-rebuild`) for system-level config:
- **Config file**: `machines/darwin-system.nix`
- **Homebrew casks**: Only for apps that self-update (e.g. Docker) or aren't in nixpkgs; prefer nixpkgs otherwise for reproducibility and rollback.
- **Local tap**: `homebrew-tap/Casks/` is registered as `wlritchi/wlrenv`; list as `wlritchi/wlrenv/NAME` and add to `nix-homebrew.trust.casks`. Update `version` and `sha256` (`curl -L URL | sha256sum`).
- **Upgrades**: `onActivation.upgrade` updates casks to pinned tap versions; casks with `auto_updates true` need `greedy = true`.

## Environment Integration
- Development environment tools (`fnm`, `mise`, etc.): `mise` is optional and activated only if on PATH. Non-interactive bash (e.g. agent shells) gets shims since activation hooks run from the prompt.
- Terminal multiplexers (`tmux`, `zellij`), enhanced shell (`xonsh`), and command wrappers.

## Agent Notes
After each session, update this file (`AGENTS.md`, symlinked as `CLAUDE.md`) with any important learnings about working with this repository. Keep it under 24,000 bytes (Antigravity's per-file rule cap).

- **Commit signing is required**: This repo syncs across multiple machines that verify signatures. Do not use `--no-gpg-sign`; wait for the user to have their YubiKey available if signing fails.
- **FreeCAD preferences**: Set in `_WLR_SETTINGS` in `dotfiles/.local/share/FreeCAD/v1-1/Mod/WlrPrefs/Init.py`, not `user.cfg` (overwritten on exit). FreeCAD runs `Init.py` with `exec()` and separate globals/locals, so functions there cannot see module-level names. Shortcuts go in `BaseApp/Preferences/Shortcut` (`Shortcut/Settings` holds settings like `ShortcutTimeout`). Sketcher always deletes on Delete via its own event filter. Test against a copy of `user.cfg`: `freecadcmd --user-cfg COPY -c ...` or `QT_QPA_PLATFORM=offscreen freecad --user-cfg COPY script.py` (write results to a file, then `os._exit(0)`). The GUI ignores `--module-path` and loads only the linked add-on from main.
- **Neovim plugin updates**: When updating nvim plugin configs, ask the user to open nvim and let Lazy sync/update before committing so `lazy-lock.json` stays updated.
