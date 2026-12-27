# SSH agents, signing and YubiKeys

## A prompt appears on the wrong machine

Check `~/.local/state/wlrenv/wlr-fwd.log` first. It records every selection and
hold. `wlr-fwd kind` reports `local`, `remote` or `none`.
`$XDG_RUNTIME_DIR/wlr-fwd/selected` holds the selected PID.

- tmux panes and services use fixed sockets in `$XDG_RUNTIME_DIR/wlr-fwd/`.
  Hooks in `dotfiles/.tmux.conf` and `sshx` tell `bin/ssh/wlr-fwd` which machine
  is active. Use [the tmux startup helpers](../../bin/tmux/AGENTS.md) or
  `wlr-fwd local-terminal CMD` outside tmux.
- Only interactive `sshx` sessions (local stdin is a terminal and remote
  `SSH_TTY` is set) select. Ending an unselected session changes nothing.
  Background polling must never pin a host. `sshx [options] [--] HOST COMMAND...`
  wraps remote commands so `hyperspace attach` with `[attach] ssh = "sshx"`
  (client 0.19.0+) selects the attaching client.
- `sshx` sends `WLR_FWD_ORIGIN` (the forwarded agent's machine) and forwards
  `ssh-fwd/HOST.sock`. That socket points at none while the selected agent
  is on HOST. A ControlMaster waits on agent session-bind, so forwarding
  back to the origin can hang both masters.
- The signer prompts only on a tmux pane, `SSH_TTY` or console, never on
  agy's per-command PTYs. Claude Code's SessionStart hook
  `wlr-fwd claude-session-start` points background sessions at `wlr-fwd`,
  `wlr-sk-helper` and environment.d `SSH_ASKPASS`. `wlr-fwd session-start`
  holds host tmux focus events until local input.

See the [agent selection design](../specs/2026-11-29-agent-selection-design.md).

## Linux desktop agents

`machines/yubikey-desktop.nix` is off by default and enabled on amygdalin and
manzanate. It runs `ssh-agent` (`$XDG_RUNTIME_DIR/ssh-agent`), `ssh-agent-fwd`
(forwarded by `sshx`) and `pass-fwd`. `wlr-ssh-add` loads keys into both SSH
agents with one prompt. `sshKeyLifetime` bounds key lifetime. Each use of the
forwarding agent needs wayprompt confirmation. Unanswered confirmations deny
after `custom.yubikey-desktop.confirmTimeout` (60 s).

Set `SSH_AUTH_SOCK` (wlr-fwd link) and `SSH_ASKPASS` only in environment.d.
Setting them in shell init would overwrite agents forwarded into SSH sessions.
The module writes `~/.gnupg/gpg-agent.conf` with Nix `pinentry-wayprompt` and
reloads gpg-agent on changes. Remove an older file before the first rebuild and
log in again afterward. Since nixpkgs removed wayprompt, `flake.nix` uses
the `wayprompt` input (LordMZTE's fork) and applies an aarch64 patch from
`machines/pkgs/`.

## Identity order and Git verification

Set `custom.ssh-identities.order` per host in the private overlay.
`machines/ssh-identities.nix` writes the preferred YubiKey order to
`~/.config/wlrenv/ssh-identities`. `wlr-fwd` points
`~/.ssh/wlr-fwd/identity-{1..4}` and their `.pub` files at the selected
client's keys. `sshx` sends `WLR_FWD_IDENTITIES`. Remote slots have only
`.pub` files. `config/git/common` sets `user.signingKey` to slot 1 unless
`~/.gitconfig` overrides it. Put host-specific SSH config in a private overlay
`.ssh/config` patch or `~/.ssh/config.d/`. See the
[identity order design](../specs/2026-11-29-ssh-identity-order-design.md).

`config/git/common` sets `gpg.ssh.program = wlr-git-ssh-verify` and
`gpg.program = wlr-git-gpg-verify`. The Nix profile supplies caching versions
from `rust-utils/git-verify-cache`, with fallbacks in `bin/git/`. Signing uses
`wlr-git-ssh-sign` in `bin/git/` and `lib/git-ssh-sign.py`. Never give a
Nix-provided binary the name `wlr-git-ssh-sign`. The cache execs that name for
signing and would call itself.

## Password forwarding

`src/wlrenv/pass_fwd/` lets remote `pass` decrypt with a local YubiKey over
a per-host socket forwarded by `sshx`. A pinentry dialog confirms the entry
name before forwarding card-key requests to gpg-agent's extra socket.
`hooks/post-upgrade` uses `bin/meta/wlr-pass-fwd-home` to build `~/.gnupg-fwd`
from private overlay `config/pass-fwd/`. After key changes (expiry extension
or `secwrap rotate-meta`), run `wlr-pass-fwd export-keys` and commit the
private overlay. See the [pass forwarding design](../specs/2026-10-09-pass-forwarding-design.md).
