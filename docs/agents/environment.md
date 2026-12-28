# Shell startup and service environments

`bootstrap.sh` handles initial setup. `env` defines variables, `env.bash`
initializes the shell and `xonshrc.py` configures Xonsh. Shell startup never
runs [updates](updates.md). `env.bash` puts `~/.nix-profile/bin` ahead of
`~/.local/bin` on PATH. Check fnm and mise when troubleshooting tool versions.
Activate mise only when present on PATH. Non-interactive Bash (including agent
shells) gets shims because activation hooks run from the prompt.

## Linux user services and desktop login

- User services get PATH from environment.d (`machines/service-env.nix`).
  Extend it with `custom.service-env.path` in the private overlay. Never import
  shell PATH into the user manager. Reload environment.d changes with
  `systemctl --user daemon-reload`. `env.bash` pushes only host variables
  into [tmux](../../bin/tmux/AGENTS.md) via `wlr_push_tmux_host_env`.
- Only `~/.initial-session` sets `WLR_FIRST_SHELL` to exec `autorun/$HOSTNAME`.
  Autorun starts niri via `wlr-niri-session`, which shadows `niri-session` and
  imports only logind variables. A drop-in runs `wlr-niri-exec` with
  `wlr_canonical_env --login` to give the desktop the full login environment
  while keeping the manager's environment separate.
- `machines/bluetooth-autoconnect.nix` (option `custom.bluetooth-autoconnect`)
  connects to trusted headphones when the user manager starts. BlueZ itself
  reconnects only after a lost link, not after a boot.

See the [service environment design](../specs/2026-12-06-service-environment-design.md)
and [SSH agent variables](ssh.md).

## Where to find commands

`bin/` groups scripts by function. See `bin/early/` for message helpers,
`bin/meta/` for repository management, `bin/git/` and `bin/aliases/` for Git,
`bin/crypto/` for JWT tools, `bin/ssh/` for SSH/Mosh, `bin/k8s/` for Kubernetes,
`bin/wayland/` and `bin/xorg/` for display servers, `bin/shims/` for wrappers,
`bin/webservice/` for web services and `bin/vendor/` for third-party tools.
Shell integrations include tmux and zellij. Sounds and images live in `assets/`.
