# tmux startup, restore and environment

Start the user's server with `wlr-tmux-attach` or `wlr-ensure-tmux-running`.
Only the socket named `default` loads plugins, runs startup and invokes
[SSH agent selection](../../docs/agents/ssh.md) hooks. Servers using a separate
socket (`-L` or `-S`) get settings and keys only. Use `tmux -L NAME` throughout
tests, including teardown. See `test_named_server_does_not_restore_or_select`
in [the first-use tests](../../tests/test_tmux_first_use.py).

## Restore

`dotfiles/.tmux.conf` runs `bin/tmux/wlr-tmux-on-start` once per default server.
It loads `env.bash` with `WLR_ENV_ONLY=1`, repairs torn pane contents with
`wlr-tmux-repair-pane-contents`, runs resurrect restore (continuum restore is
off) and sets `@wlr-ready`. Check `~/.local/state/wlrenv/tmux-on-start.log`.
Wait for readiness with `wlr_tmux_wait_ready` in `lib/wlr-tmux.bash`.
See the [first-use design](../../docs/specs/2026-11-29-tmux-first-use-design.md).

Reuse windows with `wlr-tmux-window`. Use `wlr-tmux-pane-history` for history.
The old `wlr-open-tmux-sessions` helper referenced by `xorg/xsession.sh` has
been removed.

## Host environment

Host variables (`wlr_tmux_host_vars`) enter tmux from niri via `wlr-tmux-env`.
Xonsh (`on_precommand`) and Claude Code Bash (`lib/wlr-tmux-env.bash` via
SessionStart) refresh them at most once a minute. See
[the shell and service environment](../../docs/agents/environment.md).
