# tmux on first use: one server, restored before use, with a current environment

Extends [agent selection](2026-11-29-agent-selection-design.md), which already gives one tmux
server with a clean global environment.

## Goal

- Any entry point can be the first to need tmux: a terminal (`env.bash`), `sshen` or `moshen`, a
  plain `tmux` command, the niri startup, or a systemd user unit (for example a service that
  resumes a program in a window after a reboot). All of them use the same server and the same
  sessions.
- When the server starts, resurrect restores the saved sessions, whoever started it. Nothing that
  needs a saved session or window uses the server before the restore is done.
- A resume or reattach for a window (a resume service, the niri terminal restore) waits for the
  restore, then uses the saved window if it exists.
- The server's global environment is the same, whoever started it. Host-level variables that
  appear later (a graphical session) reach new panes, and shells that ask for them.
- A torn pane-contents save does not lose the contents of a pane. The restore takes the pane's
  contents from an earlier capture.

## Problems now

- tmux-continuum skips its automatic restore if another tmux server runs when the main server
  starts. A service that starts its own server (`tmux -L NAME`) at boot thus stops the saved
  sessions from being restored.
- `wlr-ensure-tmux-running` waits 30 seconds and hopes that the restore is done.
- `wlr-tmux-attach -A -s NAME` can make the session NAME before resurrect restores it. resurrect
  does not restore a session that exists, so the saved windows of NAME are lost.
- A server started by a systemd unit gets the environment of the unit: a short `PATH`, and no
  graphical variables. Panes inherit this environment.
- A pane that starts before the graphical session never gets `WAYLAND_DISPLAY`, so programs that
  need a dialog (for example `wlr-git-ssh-sign`) fail in it.
- `__cd` returns 1 after a successful `cd` when `FNM_MULTISHELL_PATH` is not set, so
  `cd DIR && COMMAND` does not run COMMAND.

## Design

### Start and restore in tmux.conf

`~/.tmux.conf` runs `wlr-tmux-on-start` once, when the server starts (`run-shell -b` in an
`if -F` block, guarded by the server option `@wlr-started`, so that `source-file` does not run it
again). Thus the restore
happens for every way to start the server, including a plain `tmux`. `wlr-tmux-on-start`:

1. Sets the canonical global environment (next section).
2. Repairs the pane contents (see "Torn pane-contents saves").
3. Runs the resurrect restore script.
4. Sets the server option `@wlr-ready` to 1.

If a step fails, it logs the error and still sets `@wlr-ready`, so that waiters do not wait for the
full timeout. A server that started more than two minutes before the hook runs (a server from
before this change, at its first `source-file`) has live sessions, so the hook only sets
`@wlr-ready` there. `@continuum-restore` is off. tmux-continuum still does the periodic saves.

Only a server whose socket is named `default` loads the plugins, runs `wlr-tmux-on-start`, and
runs the `wlr-fwd` setup and hooks. A server from `tmux -L NAME` or `tmux -S PATH`, such as an
agent's test server, gets only the settings and keys. Without this, such a server restored copies
of the user's sessions, and its continuum saves replaced the saves of the real server.

### Canonical global environment

The process that starts the server gives the server its environment. To make the global
environment the same for every start, `wlr-tmux-on-start` runs `env.bash` in a new mode that only
exports variables (`WLR_ENV_ONLY=1`: no prompts, no update check, no exec of tmux or xonsh), and
copies the result into the global environment with `set-environment -g`. It leaves out the
per-connection variables (`wlr_tmux_clean_env`), the shell reentrancy guards and shell-internal
variables. `wlr_canonical_env` in `lib/wlr-tmux.bash` does this; `wlr-niri-exec` uses it too
(docs/specs/2026-12-06-service-environment-design.md).

### Host-level variables that appear later

The host variables are: `WAYLAND_DISPLAY`, `NIRI_SOCKET`, `DISPLAY`, `XAUTHORITY`,
`XDG_CURRENT_DESKTOP`, `XDG_SESSION_DESKTOP` and `XDG_SESSION_TYPE`. The list is in
`lib/wlr-tmux.bash`, in one place. These variables describe the machine, not the client, so they
do not conflict with the agent selection design.

- The niri startup, and each interactive local shell outside tmux (`wlr_push_tmux_host_env`), copy
  the host variables into the global environment of a running server. A new pane gets them.
- xonsh asks tmux for the host variables before a command, at most once each minute
  (`on_precommand`, with the time of the last check kept in the shell). It sets each variable that
  tmux has and unsets each one that tmux has removed.
- Claude Code runs the script named by `CLAUDE_ENV_FILE` before each Bash command. Each command is a
  new bash, so the debounce uses a cache file: `wlr-tmux-env` writes the export lines to
  `$XDG_RUNTIME_DIR/wlr-tmux/host-env` when that file is older than one minute, and the script
  sources it.

A server without a graphical session has no host variables, so nothing changes there.

### Waiting for the restore

`lib/wlr-tmux.bash` gets `wlr_tmux_wait_ready [TIMEOUT]`, which polls `@wlr-ready`. If a server
runs without `@wlr-started` (it started before this change), the function treats it as ready.

- `wlr-tmux-attach` with `-s NAME`: starts the server with a detached placeholder session if no
  server runs, waits for the restore, and then runs `new-session` with a `kill-session` of the
  placeholder after it (a server with no sessions stops). A plain attach (no name) does not
  wait.
- `wlr-ensure-tmux-running`: starts the server if needed and waits for the restore, in place of
  the 30-second sleep.
- The niri startup runs `wlr-niri-restore-tmux` after `wlr-ensure-tmux-running`, so the restore
  is done before it lists detached sessions.

### Starting from a systemd unit

A server that a unit starts is in the unit's cgroup, so it stops with the unit. When
`INVOCATION_ID` is set (on Linux), the start goes through `systemd-run --user --scope`. With
lingering, the server then lives until the user stops it. Without lingering, it lives until the
user manager stops, as a unit does.

### Resume or reattach a window

`wlr-tmux-window [-s SESSION] [-c DIR] NAME -- COMMAND...` starts the server if needed, waits for
the restore, and then:

- makes SESSION (detached) if it does not exist;
- if the session has a window NAME and its pane runs only a shell (resurrect gives a shell to a
  restored pane whose program it does not restart) or is dead, runs COMMAND in that pane with
  `respawn-pane -k`;
- if the window runs another program, leaves it alone;
- if there is no window NAME, makes it with COMMAND.

It prints the target (`SESSION:NAME`).

tmux gives a new pane the `PATH` of the client that makes it, not the `PATH` of the global
environment. `wlr-tmux-window` can run with the short `PATH` of a unit, so it, and
`wlr-tmux-attach`, pass the global `PATH` to the panes that they make.

A resume service uses `wlr-tmux-window -s SESSION NAME -- COMMAND` in place of its own server. On
a tty it attaches with `wlr-tmux-attach -A -s SESSION`. In niri, the terminal restore shows that
session like any other detached session.

The placeholder sessions are named `wlr-start-PID`. The niri terminal restore runs after
`wlr-ensure-tmux-running`, so the restore is done when it lists the detached sessions, and it
skips the placeholders.

### Torn pane-contents saves

`wlr-tmux-repair-pane-contents` runs before the restore, and in place of
`wlr-fix-tmux-resurrect`, which it includes (the `last` link and the whole-archive check).

1. For each pane in `last`, it reads the pane's capture from `pane_contents.tar.gz`.
2. A capture is torn if it is missing, empty, or has fewer non-blank lines than the larger of 3
   and 10% of the largest capture of the same pane in the past day.
3. For a torn capture, it searches the `pane_contents.*.tar.gz` backups, newest first. It uses the
   first capture of the pane that is not torn, from a backup whose snapshot (the
   `tmux_resurrect_*.txt` that was `last` at the time of the backup) has the same pane with the
   same window name and directory. Pane IDs are positions, so this check stops a capture of an
   unrelated pane that had the same ID.
4. It writes a new `pane_contents.tar.gz` and keeps the old one as `pane_contents.torn.TIMESTAMP.tar.gz`.
   It logs each pane that it replaced, and the backup it used.

`resurrect-restore` (interactive selection of a capture for the current pane) becomes
`bin/tmux/wlr-tmux-pane-history`, for the cases that the automatic repair does not catch.

### `__cd`

`__cd` returns the status of `builtin cd`, and ignores the status of the fnm check.

## Limits

- A pane keeps the environment that it started with. Only programs that ask (xonsh, Claude
  Code's Bash commands) get host variables that change later.
- The torn-capture test is a heuristic. A pane that the user cleared shortly before a save can
  look torn, and then gets an older capture. The old archive is kept, so this can be undone.
- `systemd-run` and `/proc` are Linux only. On macOS, a unit-like start (launchd) is not covered.
