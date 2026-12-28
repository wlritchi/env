# Working in .wlrenv

This repository manages shell tools, dotfiles and Home Manager configurations across
GNU/Linux and macOS. Resolve file paths from the repository root and Markdown links
from the file containing them.

## Rules for every task

- Work in an in-project Git worktree. **Sign every commit.** Other machines verify
  signatures before syncing. Never use `--no-gpg-sign`. If signing fails, wait for
  the user's YubiKey.
- Indent with four spaces. Use descriptive names and lowercase function names
  with underscores.
  Start Bash scripts with `#!/usr/bin/env bash` and `set -euo pipefail`. Document
  dependencies at the top. Prefer paths relative to `$WLR_ENV_PATH`.
- Support GNU/Linux and BSD/macOS. Detect features and provide fallbacks (e.g. for
  `stat`). Use `wlr-err`, `wlr-warn`, `wlr-ask` and `wlr-good` for informative messages.
- Start the user's tmux via `wlr-tmux-attach` or `wlr-ensure-tmux-running`.
  Isolate tests with `tmux -L NAME` on every command, including `kill-server`.

## Find the relevant instructions

Before changing a subsystem, read only the guides that cover the task. Follow links
to specs as needed. For example, a new Homebrew cask needs the Nix guide. A missing
SSH signing prompt in tmux needs the SSH guide.

| Task or entry point | Guide |
| --- | --- |
| `dotfiles/`, private overlays, patches, symlinks, sync hooks, drift or reconciliation | [Dotfiles](docs/agents/dotfiles.md) |
| Flakes, `machines/`, Home Manager, packages, `wlr-nix-rebuild`, `wlr-update-locks`, uv pins, macOS or Homebrew | [Nix](docs/agents/nix.md) |
| `rust-utils/`, Cargo hooks, rustup or garbage collection | [Rust](rust-utils/AGENTS.md) |
| Shell startup, `env.bash`, Xonsh, mise, PATH, environment.d, user services, niri login or the `bin/` layout | [Environment](docs/agents/environment.md) |
| `wlr-update`, hourly jobs, pending work or Git fast-forward | [Updates](docs/agents/updates.md) |
| tmux startup, restore, windows, pane history or host variables | [tmux](bin/tmux/AGENTS.md) |
| YubiKey, `sshx`, `wlr-fwd`, agent selection, SSH identities, Git signing, GPG or signature verification, `pass-fwd` | [SSH and keys](docs/agents/ssh.md) |
| Claude Code, ccpatch, Codex or Antigravity (agy) defaults, model hook, memories or usage telemetry | [CLI configuration](docs/agents/cli.md) |
| Codex input, voice, Foot key events or Hyperspace attach wrappers | [Codex input](docs/agents/codex-input.md) |
| Hyperspace launcher, server, statusline, Subspace plugins or relay | [Hyperspace and Subspace](docs/agents/sessions.md) |
| Neovim (`nvim`) plugins, Lazy lockfile or language servers (LSP) | [Neovim](docs/agents/neovim.md) |
| niri bindings, niri-spacer, LibreWolf, FreeCAD or mpv | [Desktop applications](docs/agents/desktop.md) |

## Maintaining instructions

After each session, record important repository learnings in the relevant guide.
Keep general rules and the index here. Use a local `AGENTS.md` for a single directory
and `docs/agents/` for topics that span directories. Link both here with ordinary
Markdown links so they load on demand. Keep each file under 24,000 bytes (Antigravity
limit). At the root and in each local pair, keep `CLAUDE.md` symlinked to `AGENTS.md`.

Shared instructions for all repositories live in `dotfiles/.agents/AGENTS.md`.
Claude-only rules such as worktree merge steps live in `dotfiles/.claude/rules/`.
