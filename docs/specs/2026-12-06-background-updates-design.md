# Background updates: a timer applies updates, and the user does only the steps that need them

## Goal

- wlrenv updates itself on a schedule, also when no new shell starts.
- A new shell never waits for an update, and never asks a question about one.
- The steps that need the user (a decision, a YubiKey touch for a signature, sudo) wait until the
  user runs `wlr-update`. The steps that do not need the user do not wait for them.
- The user sees that a step waits, on each kind of connection: a local terminal, a tty, ssh
  (also `sshx` without tmux), and tmux, local or remote.

## Problems now

- `env.bash` runs `wlr-check-update` in the foreground, at most once an hour, in the first
  interactive shell after the hour. This shell is usually a new tmux pane or an ssh login. It
  waits for the fetch, the reconcile, the Nix rebuild, and the other post-upgrade steps, which can
  take minutes.
- The update can ask questions in that shell: `wlr-reconcile-dotfiles` hunks, `wlr-sync-dotfiles`
  decisions, a signature for each rebased commit, and sudo for `darwin-rebuild switch` on macOS.
- A machine that gets no new interactive shell gets no updates.
- If the post-upgrade hook fails, no later run does it again, because the next run finds no new
  commits.

## Design

### Two modes of one command

`bin/meta/wlr-update` replaces `wlr-check-update`.

- `wlr-update` runs in the foreground, and can prompt: it is the old update, without the hourly
  limit. The user runs it when the prompt shows that a step waits, or at any other time.
- `wlr-update --auto` is for the timer. It never prompts, never signs, and never uses sudo. It
  reads no input (stdin is `/dev/null`), sets `GIT_TERMINAL_PROMPT=0`, and writes its output to
  `~/.local/state/wlrenv/update/auto.log` (moved to `auto.log.1` above 1 MB).
- `wlr-update --status` prints the steps that wait.

A lock (a directory with the PID, `~/.local/state/wlrenv/update/lock`) lets one run at a time. A
lock with a dead PID is stale and is removed. `--auto` stops if another run holds the lock;
`wlr-update` waits for it.

### Steps in each mode

| Step | `wlr-update` | `wlr-update --auto` |
| --- | --- | --- |
| No network | warn, skip the fetch, do the other steps | stop, change nothing |
| Dotfile drift | `wlr-reconcile-dotfiles` (on a terminal) | `--check`; on drift, record it and stop before the fetch |
| Fetch, signature check, fast-forward | yes | yes |
| Local commits that diverge from upstream | rebase (signs each commit) | record it, skip that repo |
| Post-upgrade hooks | if the checkouts are not the applied commits | same, with `WLR_UPDATE_AUTO=1` |

The drift check stops the auto run, because the reconcile must see the old upstream: it separates
the user's edits from upstream changes (see
[dotfile drift reconciliation](2026-10-03-dotfile-drift-reconciliation.md)).

### Applied commits

`~/.local/state/wlrenv/update/applied` holds the HEAD of the public repo and of the private
overlay (`-` if there is none) for which the post-upgrade hooks last completed. A run runs the
hooks when the checkouts are at other commits. So a hook that failed runs again on the next run,
and a `git pull` or a merge into main by hand also gets the post-upgrade steps. The first run on a
machine (no file) records the current commits and does not run the hooks.

`WLR_UPGRADE_OLD_COMMIT` is the applied public commit.

### Steps that the hooks defer

In auto mode, `wlr-update` sets `WLR_UPDATE_AUTO=1` and `WLR_UPDATE_DEFER_FILE` for the
post-upgrade hooks of both repos. A hook step that needs the user appends one line to that file
and is skipped. The public hook defers:

- `wlr-sync-dotfiles` decisions. The sync runs with stdin from `/dev/null`, so it answers each
  question with no and fails, as in the git hook.
- `darwin-rebuild switch`. `wlr-nix-rebuild --no-sudo` runs `home-manager switch` and
  `darwin-rebuild build`, and exits with 75 if the new system differs from the current one.
- The one-time glibc locale repair, which uses sudo.

If a hook defers a step, `applied` does not change, and `deferred` records the commits and the
lines. Until the commits change, auto runs do not run the hooks again (each run would repeat the
same Nix evaluation for nothing); they copy the lines into the pending file. `wlr-update` runs the
hooks again in the foreground, and they do the deferred steps. The other steps are idempotent.

### The pending file

At the end of each run that does not stop early, `wlr-update` writes
`~/.local/state/wlrenv/update/pending`: one line for each step that waits for the user, and one
line (`failed: ...`) for each step that failed. If there are no lines, it removes the file. The
indicators only check whether the file is empty, so they cost one `stat`:

- The bash and xonsh prompts show `[wlr-update]`. This covers each kind of connection, because
  the file is on the machine that the shell runs on. The text is ASCII, for the Linux console.
- The tmux status line shows `[wlr-update]` while the server option `@wlr-update` is set.
  `wlr-update` sets or unsets it after it writes the file, and `wlr-tmux-on-start` sets it when a
  server starts. Each client of the server sees it, also a remote one.
- A new interactive shell prints each line as a warning, where `env.bash` ran the update before.

### Exit status

- `wlr-update`: 0 if no step waits and no step failed, else 1.
- `wlr-update --auto`: 1 if a step failed, else 0. A step that waits for the user is not a
  failure of the unit.

### The timer

`machines/wlr-update.nix` (on by default; `custom.wlr-update.enable = false` turns it off) runs
`bin/meta/wlr-update-service` every hour:

- Linux: a systemd user timer, `OnCalendar=hourly`, `Persistent=true` (a run that a suspend or a
  shutdown missed occurs at the next start), `RandomizedDelaySec=10min`. The service is
  `Type=oneshot`, so it has no start timeout.
- macOS: a launchd agent with `StartInterval = 3600`.

The service runs `home-manager switch`, which reloads the units and agents that changed. A
reload of the update unit itself would stop the switch. So the unit and the agent name no Nix
store path: the service is a script in the checkout, and launchd runs it with the bash of the
home-manager profile. The systemd unit also has `X-SwitchMethod=keep-old`.

`wlr-update-service` starts from a clean environment (the service manager's environment can
hold the variables of an old shell, such as the `WLR_ENV_PATH` of a removed worktree), sets
`WLR_ENV_PATH` to its own checkout, sources the Nix daemon profile, changes to `$HOME` (`darwin-rebuild build`
writes `./result`), sources `env.bash` in env-only mode (`WLR_ENV_ONLY=1`) for `PATH` and the other
variables, and runs `wlr-update --auto`.

## Non-goals

- Shells that started before an update keep their old environment, as before. A marker for such
  shells would show in nearly every long-lived tmux pane.
- No push notifications. A desktop notification reaches only the local seat; the indicators
  reach each connection.
- `wlr-update --auto` never signs, also when a signing agent is available: a YubiKey touch or a
  confirmation that the user did not start teaches the user to approve requests without a
  reason.
