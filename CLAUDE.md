# .wlrenv Guidelines

## Repository Overview
This repository contains dotfiles, shell scripts, and utility functions for Linux/Unix environments. It provides a consistent shell experience across multiple machines with smart handling of platform differences.

## Core Commands
- Sync dotfiles: `wlr-sync-dotfiles`
- Check for updates: `wlr-check-update`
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
  - Patched files are rendered to `rendered/$path` (public or private repo) and symlinked from `$HOME`. Each render also writes `rendered/$path.reference`, a pristine copy of the output. If a program edits the rendered file, `wlr-sync-dotfiles` shows the diff against the reference and asks before re-rendering over it.
  - `wlr-reconcile-dotfiles` (Python, `src/wlrenv/reconcile_dotfiles.py`) folds such drift back into the repos. It compares each live dotfile with its reference (or the committed base for unpatched files), also catching files a program replaced with a regular file, runs the repo's pre-commit hooks on the live content first so formatting churn is not drift, then walks hunks `git add -p` style: revert, leave, or accept into public/private at global, uname, or host scope. Accepted hunks edit the base file or create/update a patch, the file is re-rendered and re-linked, and the repo changes are staged and offered for commit. `--check` reports without prompting. `wlr-check-update` runs it before pulling so installed drift is separated from upstream changes, and rebases local commits onto upstream instead of failing the fast-forward.
  - `wlr-sync-dotfiles --resolve [PATH...]` prints each file's base and patch layers; the reconcile tool uses this so the layering rules live only in the sync script.
- `patches/`: Patches layered onto dotfiles: `patches/global/`, `patches/uname/$(uname)/`, `patches/host/$HOSTNAME/` (applied in that order; private repo patches after public ones). `global` mainly serves the private overlay, which cannot edit a public base file directly.
  - The `verify-patches` pre-commit hook (`bin/meta/wlr-verify-patches`) renders every patched file for every host x uname combination found in the public repo and the private overlay, using `wlr-sync-dotfiles --resolve --hostname H --uname U` for the layering. It fails on a patch that does not apply, has no base file, or is not listed as a layer. Put the host's OS in `patches/host/$HOSTNAME/.uname` (e.g. `Linux`) so the hook skips combinations that cannot occur, such as a Linux host with the Darwin patches; unpinned hosts are checked against every uname.
  - The `sync-dotfiles` hook (`bin/meta/wlr-sync-dotfiles-hook`) runs `wlr-sync-dotfiles` on post-commit, post-merge, post-rewrite, and post-checkout, so committing or merging in the main checkout updates the rendered files and links. The private overlay runs the same script from its own `.pre-commit-config.yaml` (template in the `init-private-overlay` skill). It skips linked worktrees, other clones, and commits in the middle of a rebase. It cannot prompt, so drifted rendered files and links to files with other content are left alone and the hook fails with a reminder to run `wlr-sync-dotfiles` by hand. A dangling link, or a link to a file with the same content, is updated without a prompt. After changing `default_install_hook_types`, run `prek install` to install the new shims.
- `rust-utils/`: Standalone Rust utilities (see rust-utils/README.md for details)
  - Built via Nix derivations in `machines/pkgs/`
  - Binaries installed to `~/.nix-profile/bin/` (e.g., `niri-spacer` → `~/.nix-profile/bin/niri-spacer`)
  - Automatically built on `wlr-check-update` via `hooks/post-upgrade` → `wlr-nix-rebuild`
  - For development: run `cargo build` in the utility's directory inside the `rust` devShell (`nix develop --impure ~/.wlrenv#rust`), which has the rustc that the derivations use. The cargo pre-commit hooks (`bin/cargo-pre-commit-wrapper.sh`) run in that shell, kept as a GC-rooted profile at `~/.local/state/wlrenv/rust-dev-shell`.
- rustup toolchains: the Nix rustup patches each toolchain it installs to use store paths (glibc, zlib, its own `ld-wrapper.sh`) without GC roots, so a garbage collection after a rustup update breaks linking. `bin/meta/wlr-rustup-gcroots` (run from `hooks/post-upgrade`) roots those paths in `~/.local/state/wlrenv/rustup-gcroots/`, points linker wrappers at the current rustup, and reports toolchains that need a reinstall. `--check` reports only.

- Git signature verification: `config/git/common` sets `gpg.ssh.program = wlr-git-ssh-verify` and `gpg.program = wlr-git-gpg-verify`. The Nix profile provides caching versions of both (`rust-utils/git-verify-cache`); the `bin/git/` files with the same names are fallbacks for machines that have not rebuilt yet. Signing calls go on to `wlr-git-ssh-sign` (a bash dispatcher in `bin/git/`), which runs `lib/git-ssh-sign.py` to ask for confirmation. Do not name a Nix-provided binary `wlr-git-ssh-sign`: the cache execs that name for signing, so it would call itself.

- `pass-fwd` (`src/wlrenv/pass_fwd/`, spec `docs/specs/2026-10-09-pass-forwarding-design.md`) lets `pass` on a remote machine decrypt with the local YubiKey. `sshx` forwards a per-host socket of the `pass-fwd` user service, which passes only card-key requests to gpg-agent's extra socket, and shows a pinentry confirm dialog with the entry name (found from the ciphertext in the local store) before the agent sees `PKDECRYPT` or `PKSIGN`. `hooks/post-upgrade` builds `~/.gnupg-fwd` on each machine (`bin/meta/wlr-pass-fwd-home`) from the recipients' public keys in the private overlay's `config/pass-fwd/`. After a key changes (for example an extended expiry date or `secwrap rotate-meta`), run `wlr-pass-fwd export-keys` and commit the private overlay.

## Nix Integration
This repository uses Nix Flakes with home-manager for declarative package and environment management:
- **Flake configuration**: `flake.nix` defines a single `homeConfigurations.default` that uses impure evaluation to resolve system, hostname, and username from environment variables (`NIX_SYSTEM`, `NIX_HOSTNAME`, `USER`)
- **Package declarations**: `machines/common.nix` declares common packages across all systems
- **Custom packages**: `machines/pkgs/` contains Nix derivations for local packages (e.g., Rust utilities)
- **Platform-specific configs**: `machines/linux.nix` and `machines/darwin.nix` for OS-specific settings, selected automatically based on the system
- **Host-specific overrides**: `machines/hosts/{hostname}.nix` for machine-specific customizations (loaded if file exists, on both Linux and macOS)
- **Apply changes**: `wlr-nix-rebuild` to rebuild home-manager environment (passes `--impure` and exports `NIX_HOSTNAME` automatically)
- **Other home-manager subcommands**: `wlr-nix-hm SUBCOMMAND [ARG]...` (e.g. `wlr-nix-hm news`, `wlr-nix-hm build --dry-run`) runs home-manager with the same flake, overrides, and environment as `wlr-nix-rebuild`. Both scripts share `lib/nix-flake.bash`.
- **Cross-platform QA**: Override `NIX_SYSTEM` to evaluate configs for other platforms (e.g., `NIX_SYSTEM=aarch64-darwin wlr-nix-rebuild`)
- **Update dependencies**: `wlr-update-locks` updates flake.lock (and other lockfiles). It also moves the exact uv tool pins in `machines/uv-tools.nix` (`NAME==X.Y.Z` from PyPI, `git+https://github.com/OWNER/REPO@PREFIXX.Y.Z` from tags); `uv tool install` never upgrades a tool within a range, so pin exact versions there.
- **Nix profile**: `~/.nix-profile/bin` is automatically added to PATH in env.bash (takes precedence over `~/.local/bin`)
- **Special integrations**: Uses krew2nix for declarative kubectl plugin management
- **Claude Code**: The patched `claude`, `ccpatch`, and the `cc-openai-proxy` user service come from the `ccpatch` flake input (github:wlritchi/ccpatch) via `programs.ccpatch.enable` in `machines/common.nix`. To take a new ccpatch release, run `nix flake update ccpatch`, then `wlr-nix-rebuild`.
- **subspace server**: `machines/subspace-server.nix` runs a local [subspace](https://github.com/wlritchi/subspace) server (the server that the `subspace` plugin's relay connects to) as a systemd user service or launchd agent. It is off by default; a host module or the private overlay sets `custom.subspace-server.enable = true`. Each start sets `GITHUB_TOKEN` from `gh auth token` (the `programs.gh` package) unless `environmentFile` sets it; turn `githubTokenFromGh` off on a host without a gh login. The `subspace` flake input is pinned to a release tag, and `wlr-update-locks` moves it to the newest `X.Y.Z` tag before `nix flake update`. Relays need no configuration for it: with no URL setting, a relay (plugin 1.3.0 and later) connects to `ws://127.0.0.1:8137` and reads the server's token from `$SUBSPACE_DATA_DIR/token` (default `$XDG_DATA_HOME/subspace/token`, the module's default `dataDir`). A relay uses a remote server when the plugin's `server_url` option or `SUBSPACE_WS_URL` is set; it then also needs the `token` option or `SUBSPACE_TOKEN`, and does not read the local token file. Set the options with `/plugin configure subspace@subspace`. The `NOTIFICATIONS_WS_URL` and `NOTIFICATIONS_TOKEN` names, and the `~/.claude/notifications/token` file, still work but are deprecated. `subspace-migrate-from-notifications` moves the old notifications daemon's data by hand.
- **Hyperspace launcher**: `machines/hyperspace-launcher.nix` runs `hyperspace launcher --stay` as a systemd user service or launchd agent, so that a subspace message to a stopped session resumes it. It is off by default; set `custom.hyperspace-launcher.enable = true`. The client is a uv tool pinned to a `client-vX.Y.Z` tag in `machines/uv-tools.nix` (installed at `~/.local/bin/hyperspace`, the `executable` option), and it keeps its URL and token in its own config. `claudeArgs` becomes `HYPERSPACE_LAUNCHER_CLAUDE_ARGS` and loads the subspace dev channel; the last option must not take a list of values, so the default ends with `--permission-mode auto`. Resumed sessions get the launcher's environment through `claude --bg`, not the secwrap environment, so give the relay's `SUBSPACE_WS_URL` and `SUBSPACE_TOKEN` with `launcher_env` and `launcher_secret_env` in config.toml (`hyperspace secret set NAME`; client 0.7.0 and later), or set the plugin's `server_url` and `token` options, which Claude Code stores outside the environment. The unit uses `KillMode=process` (launchd: `AbandonProcessGroup`), because `claude --bg` can start the Claude Code daemon as a child.
- **YubiKey desktop**: `machines/yubikey-desktop.nix` (Linux) runs two ssh-agents: the local agent (home-manager's `services.ssh-agent`, `$XDG_RUNTIME_DIR/ssh-agent`) and the forwarding agent `ssh-agent-fwd`, whose keys need a wayprompt confirmation for each use; `sshx` forwards only that one. `wlr-ssh-add` loads keys into both with one passphrase prompt (`sshx` and the commit hook run it). The module also runs the `pass-fwd` service, sets `SSH_AUTH_SOCK` (a `wlr-fwd` link) and `SSH_ASKPASS` in environment.d, and writes `~/.gnupg/gpg-agent.conf` with the Nix `pinentry-wayprompt` (niri tiles the pinentry that Arch selects). Remove an older `gpg-agent.conf` before the first rebuild. Each rebuild that changes the file reloads gpg-agent. `sshKeyLifetime` limits how long both agents keep keys. It is off by default; a host module sets `custom.yubikey-desktop.enable = true` (amygdalin, manzanate). Set `SSH_AUTH_SOCK` only through environment.d, not in shell init: an ssh session must keep the agent that sshd forwards. After the first rebuild, log in again so that the session gets the variables.
- **Agent selection** (spec `docs/specs/2026-11-29-agent-selection-design.md`): tmux panes and services use fixed socket paths in `$XDG_RUNTIME_DIR/wlr-fwd/`, and `bin/ssh/wlr-fwd` points them at the agents of the machine that the user is at (tmux hooks in `dotfiles/.tmux.conf`, and the remote command of `sshx`). Start tmux only through `bin/tmux/wlr-tmux-attach` or `wlr-ensure-tmux-running`, so that the server's global environment stays clean. `wlr-fwd kind` prints `local`, `remote`, or `none`; `$XDG_RUNTIME_DIR/wlr-fwd/selected` holds the selected client PID.
- **SSH identity order** (spec `docs/specs/2026-11-29-ssh-identity-order-design.md`): `custom.ssh-identities.order` (`machines/ssh-identities.nix`, set for each host in the private overlay) lists the YubiKey keys of a machine, most preferred first, in `~/.config/wlrenv/ssh-identities`. `wlr-fwd` points the slots `~/.ssh/wlr-fwd/identity-{1..4}` (and `.pub`) at the keys of the selected client, and `sshx` sends the order of the user's machine as `WLR_FWD_IDENTITIES`. For a remote client, a slot has only the public key. `dotfiles/.ssh/config` names the two slots, and `config/git/common` sets `user.signingKey` to slot 1, so a `user.signingKey` in `~/.gitconfig` overrides it. `wlr-ssh-add` loads the keys of the order file. Host-specific ssh configuration goes in a private overlay patch of `.ssh/config`, or in `~/.ssh/config.d/`.
- **tmux on first use** (spec `docs/specs/2026-11-29-tmux-first-use-design.md`): `dotfiles/.tmux.conf` runs `bin/tmux/wlr-tmux-on-start` once per server. It sets the global environment from `env.bash` in env-only mode (`WLR_ENV_ONLY=1`), repairs torn pane-contents saves (`wlr-tmux-repair-pane-contents`, `src/wlrenv/tmux_resurrect.py`), runs the resurrect restore (continuum's own restore is off), and then sets `@wlr-ready`; it logs to `~/.local/state/wlrenv/tmux-on-start.log`. Anything that needs a saved session waits for `@wlr-ready` (`wlr_tmux_wait_ready` in `lib/wlr-tmux.bash`). To start or reuse a window by name, use `wlr-tmux-window`. The host-level variables (`wlr_tmux_host_vars`: `WAYLAND_DISPLAY` and others) go into the global environment from the niri startup; xonsh (an `on_precommand` hook) and Claude Code's Bash commands (`lib/wlr-tmux-env.bash`, through a SessionStart hook) take them again at most once a minute.
- **niri-spacer**: `machines/niri-spacer.nix` (Linux) installs `niri-spacer`, which the niri config starts only if it is on the PATH. It is off by default; a host module sets `custom.niri-spacer.enable = true` (amygdalin).
- **LibreWolf**: `machines/librewolf.nix` manages the profile, prefs, and force-installed extensions. On Linux it is off by default (a host module sets `custom.librewolf.enable = true`), and it uses the distro package. That package reads policies only from `/etc/librewolf/policies/policies.json` or its own install directory, never from `~/.librewolf`. So each rebuild merges the distro's stock policies with the repo's into `~/.librewolf/policies/policies.json` (`machines/librewolf-extension.nix`), and each machine needs a one-time `sudo ln -sf ~/.librewolf/policies/policies.json /etc/librewolf/policies/policies.json`; the rebuild prints this command until the link exists. LibreWolf 161 also uses `~/.config/librewolf/librewolf` instead of `~/.librewolf` when `~/.librewolf/profiles.ini` does not exist.
- **Local input overrides**: `wlr-nix-rebuild --override-input ccpatch git+file:///home/me/ccpatch` builds one run against a local checkout. To make a machine always use it (including the automatic rebuild on `wlr-check-update`), put `ccpatch=git+file:///home/me/ccpatch` in `~/.config/wlrenv/nix-input-overrides` (one `INPUT=FLAKEREF` per line, `#` comments). Use `git+file://` rather than `path:` for git checkouts: it honors `.gitignore` and works with fsmonitor enabled. The script warns on every active override, and `nix flake update ccpatch` then only matters for other machines.

### macOS: nix-darwin and Homebrew
On macOS, `wlr-nix-rebuild` also runs nix-darwin (via `darwin-rebuild`) for system-level config:
- **Config file**: `machines/darwin-system.nix` - system-level macOS settings
- **Homebrew casks**: For apps that need to self-update (e.g., Docker) or aren't in nixpkgs
- **Local tap**: `homebrew-tap/Casks/` holds casks that homebrew-cask does not have (e.g. `icemelt`). It is registered as the `wlritchi/wlrenv` tap; list a cask as `wlritchi/wlrenv/NAME` and add it to `nix-homebrew.trust.casks`. To update one, change `version` and `sha256` (`curl -L URL | sha256sum`).
- **Upgrades**: `onActivation.upgrade` moves installed casks to the versions in the pinned taps. Casks with `auto_updates true` need `greedy = true`, or `brew upgrade` skips them.
- **When to use Homebrew**: Only for apps that manage their own updates. Prefer nixpkgs for everything else - you get reproducibility and rollback.

## Environment Integration
- Integration with development environment tools (fnm, mise, etc.). mise is optional: bash (`env.bash`) and xonsh (`xonshrc.py`) activate it only if it is on the PATH. Non-interactive bash, such as Claude Code's shell, gets shims, because the activation hooks run from the prompt.
- Terminal multiplexer support (tmux, zellij)
- Enhanced shell experience (xonsh)
- Command wrapper pattern for enhanced functionality

## Claude Notes
After each session, Claude should update this file with any important learnings about working with this repository.

- **Commit signing is required**: This repo syncs across multiple machines that verify signatures. Do not use `--no-gpg-sign`; wait for the user to have their Yubikey available if signing fails.
- **FreeCAD preferences**: set them in `_WLR_SETTINGS` in `dotfiles/.local/share/FreeCAD/v1-1/Mod/WlrPrefs/Init.py`, not in `user.cfg` (FreeCAD rewrites that file on each exit, with recent files and window layout). FreeCAD runs `Init.py` with `exec()` and separate globals and locals, so a function in that file cannot see its module-level names. Command shortcuts go in `BaseApp/Preferences/Shortcut` (`Shortcut/Settings` holds only settings such as `ShortcutTimeout`). The Sketcher always deletes on the Delete key, from its own event filter, whatever `Std_Delete` is bound to. Test with a copy of `user.cfg`, because FreeCAD saves it on exit: `freecadcmd --user-cfg COPY -c ...` for parameters, or `QT_QPA_PLATFORM=offscreen freecad --user-cfg COPY script.py` for GUI state (for example `FreeCADGui.Command.get("Std_Delete").getShortcut()`; write results to a file, then `os._exit(0)`). The GUI ignores `--module-path`, so it loads only the linked add-on from main.
- **Neovim plugin updates**: When updating nvim plugin configurations, ask the user to open nvim and let Lazy sync/update before committing. This ensures `lazy-lock.json` is updated with the correct plugin versions.
