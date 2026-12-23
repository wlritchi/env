# Agent selection: SSH and GPG requests follow the active terminal

## Goal

- tmux starts on first use: from a terminal, from the niri startup, or from `sshen` or `moshen`.
- There is only one tmux server, except for servers that are started on purpose with `-L` or
  `-S`.
- If tmux already runs, a new terminal, `sshen`, and `moshen` attach to it correctly.
- An SSH, FIDO (U2F), or GPG request that needs the YubiKey goes to the machine that the user is
  at.
- Each machine caches passphrases and PINs as its agent configuration says.
- Only a session that the user types in moves the selection. A script, a job, or a `BatchMode`
  command that runs `sshx` does not move it, also not through the rules that select again when a
  session ends.
- An agent request does not go back to the machine of the agent through the connections in both
  directions, and no agent request waits without a limit.
- Known gap: mosh forwards no sockets. If the only connection to the user's machine is mosh,
  requests fail at once with a message. A mosh client uses the forward of an ssh connection from
  the same address if one is open.

## Design

### Fixed paths and links that follow the user

A pane keeps the environment that it started with, and a tmux server keeps the environment of
the process that started it. So programs never get "which agent" from the environment. They use
fixed paths in the state directory `$XDG_RUNTIME_DIR/wlr-fwd` (on macOS, `$TMPDIR/wlr-fwd`; without either, `~/.cache/wlr-fwd`). `wlr-fwd` points these links at the
agents of the selected client:

| Link | Local client | Remote client (ssh) | mosh client |
| --- | --- | --- | --- |
| `ssh-agent.sock` | local agent | the client's `SSH_AUTH_SOCK` | none |
| `ssh-agent-fwd.sock` | local forwarding agent | the client's `SSH_AUTH_SOCK` | none |
| `gpg-agent.sock` | local gpg-agent | the client's pass-fwd socket | none |
| `gpg-fwd/HOST.sock` | local pass-fwd socket for HOST | the client's pass-fwd socket | none |
| `ssh-fwd/HOST.sock` | local forwarding agent | the client's `SSH_AUTH_SOCK`, or none if the agent is on HOST | none |

"None" is a link to a path that does not exist, so a request fails at once. A remote client
without a forwarded agent or pass-fwd socket gets "none" for that link.

The tmux global environment sets `SSH_AUTH_SOCK` to `ssh-agent.sock`, `SSH_SK_HELPER` to
`wlr-sk-helper`, and `PASSWORD_STORE_GPG_OPTS` to `--homedir ~/.gnupg-fwd`. The agent socket of
`~/.gnupg-fwd` is a link to `gpg-agent.sock`. On a YubiKey desktop, environment.d sets
`SSH_AUTH_SOCK` to `ssh-agent.sock` too, so that services follow the same selection. These values
never change, so an environment cannot become stale.

`wlr-sk-helper` runs the system `ssh-sk-helper` only when the selected client is local. Otherwise
it fails with a message, so that a remote session cannot ask for a touch on the YubiKey of the
tmux host.

`~/.gnupg-fwd` contains the public keys of all recipients in the store, so local `pass` in tmux
works through the local gpg-agent.

### Which client is selected

tmux hooks run `wlr-fwd select`:

- `client-attached` selects the client that caused the hook.
- `client-active` and `client-focus-in` (`focus-events on`) also select the client that caused the
  hook, except while a watched `sshx` session is selected (see below).
- `client-detached` selects the remaining client with the most recent activity, or local if no
  client remains. Clients of dead mosh sessions have old activity times, so they do not win. The
  tmux activity time also changes on focus events, so a local client can win without the user at
  it; tmux does not tell the hook which client left, so this hook cannot prefer its address.

An `sshx` session is also a candidate: a plain `sshx` shell (without tmux), or a remote command
that `sshx` runs, for example `hyperspace attach` with `[attach] ssh = "sshx"` (hyperspace client
0.19.0 and later; older clients run `ssh` and the attach does not register). Such a session
does not need a tmux client. A Claude Code job, for example, runs in the Claude Code daemon of the
remote machine, and the attach only copies terminal bytes. The sessions of the daemon use the
fixed paths and the selection (see "Claude Code sessions"). The remote command registers the
session when it starts and removes the registration when it ends. The command runs in a subshell,
so this also occurs after an `exec` in the command.

Only an interactive session is a candidate: `sshx` registers it only when its own stdin is a
terminal, and `wlr-fwd session-start` ignores a session without a terminal (`SSH_TTY`). A script,
a Claude Code job, or a `BatchMode` command that polls a machine thus does not move its selection.
Such a command uses the forwarded agent of its own connection, because it runs in a plain ssh
shell (see "Commit hook" and `wlr-fwd kind`).

A local terminal outside tmux selects nothing by itself: only tmux hooks and `sshx` sessions
select. A command in such a terminal can run as `wlr-fwd local-terminal COMMAND [ARG]...`, as the
niri and AeroSpace key bindings for `hyperspace attach --new` do. `local-terminal` registers its
own PID as a session, with the terminal in `WLR_FWD_TTY` (not `SSH_TTY`, which makes a client
remote), and then runs the command in its place. So the session is local, its watcher selects it
on input, and it ends with the command. In tmux, in an ssh shell, or without a terminal,
`local-terminal` only runs the command.

`wlr-fwd session-start` also starts a watcher for the session. Every few seconds (`WLR_FWD_WATCH_INTERVAL`, default 3), the watcher:

- Selects the session when its terminal (`SSH_TTY` or `WLR_FWD_TTY`) had new input and another
  connection is selected. The access time of a terminal is the time of its last input, as `w` shows it. Output
  does not change it. Linux updates it at most every 8 seconds.
- Selects a held client (see below) that had input after its hold.
- Removes the session and selects again when the session process has ended without
  `session-end`, for example after a SIGHUP.

The activity time of a session is the later of its start time and the last input on its terminal.

`client-focus-in` and `client-active` also occur without the user at the machine, for example
when a dialog or a lock screen closes. So while a watched session is selected, these hooks do not
select a client of another connection. They hold the client: `$XDG_RUNTIME_DIR/wlr-fwd/held/PID`
records the time of the event. The watcher selects the client when its tmux activity time is
later than that time and tmux shows the client as focused, that is, after a key or mouse input.
A focus-out event also sets the activity time (and has no hook here), but it removes the focus, so
it does not release the client. When the user returns to the session host and types in a local
terminal, the selection changes to local within a few seconds. Each selection removes all holds.

When a session ends (`session-end`, or the watcher finds it gone) and it is not the selected
client, the selection does not change: the end of a session that the user did not use tells
nothing about where the user is. When the selected session ends, the user was at the machine of
that session a moment ago. So a remaining client or session from the same address (the first field
of `SSH_CONNECTION`) is selected if there is one, even when a client from elsewhere, for example a
local terminal that got a focus event, has more recent activity. Otherwise the most recent
activity wins.

Each selection and hold goes to `~/.local/state/wlrenv/wlr-fwd.log` (`WLR_FWD_LOG`), with the
command that caused it, so that a wrong selection can be traced.

`wlr-fwd` finds out what a client has from the client's environment:

- No `SSH_CONNECTION`: local.
- `WLR_FWD_KIND=none` (set by `moshen`): none. But if a live client or session from the same
  address (the first field of `SSH_CONNECTION`) has a forwarded agent, the mosh client gets the
  agents and identity order of that one, and its kind is remote. Both connections come from the
  machine that the user is at, so the requests go there.
- `WLR_FWD_ORIGIN` (set by `sshx`) names this machine: local. The connection comes back from a
  remote that uses the agents of this machine, so the user is here (see "Connections back to the
  machine of the agent").
- Otherwise: remote. The forwarded agent is `SSH_AUTH_SOCK` if it is a socket. The pass-fwd
  socket is `WLR_FWD_GPG_SOCK` (set by `sshx`) if it is a socket.

The environment comes from a registration file that `wlr-tmux-attach` and `sshx` write, or, on
Linux, from `/proc/PID/environ` for clients that started tmux in another way (for example the
niri session restore). A client with no readable environment counts as local.

### Two agents on each YubiKey desktop

- The local agent (`$XDG_RUNTIME_DIR/ssh-agent`) holds keys without a confirmation constraint. Local
  processes use it. A local commit needs the commit-hook dialog and a touch.
- The forwarding agent (`$XDG_RUNTIME_DIR/ssh-agent-fwd`) holds the same keys with `ssh-add -c`.
  `sshx` forwards only this agent (`ForwardAgent PATH`). Each use from a remote machine needs a
  confirmation on the user's machine and a touch. A remote process that does not use the commit hook
  still gets the confirmation.

The forwarding agent runs with the graphical session, because its confirmation dialog needs
Wayland. Its `SSH_ASKPASS` shows Allow and Deny buttons for confirmations
(`SSH_ASKPASS_PROMPT=confirm`) and a message for touch requests.

`wlr-ssh-add` loads keys into both agents and asks for the passphrase once. `sshx` runs it before
it connects when the selected client is local, and the commit hook runs it when the selected
client is local. A remote machine never loads keys into a forwarded agent: the key would come from
the remote's key file, without `-c`, and the passphrase prompt would be on the remote. If a
forwarded agent does not have the key, the commit hook tells the user to run `wlr-ssh-add` on
their machine.

`custom.yubikey-desktop.sshKeyLifetime` sets the maximum key lifetime of both agents. gpg-agent
keeps its own cache settings.

While a confirmation dialog is open, ssh-agent answers no other request. OpenSSH sends a
session-bind request to the agent, and waits for the answer, each time it opens a forwarded agent
channel (`ssh_agent_bind_hostkey` in `client_request_agent`). This stops the whole ControlMaster,
with all its sessions. So a dialog on a screen that nobody looks at would stop ssh through each
master that forwards that agent, and `ServerAliveInterval` cannot help, because the master sends no
keepalives while it waits. The confirmation is therefore a Deny after
`custom.yubikey-desktop.confirmTimeout` seconds (default 60; null waits without a limit). The
dialog shows the limit.

Destination constraints (`ssh-add -h`) cannot replace `-c`: ssh-agent refuses a constrained key
for signatures that are not SSH authentication, such as git signatures.

### Commit hook

The hook decides between local and remote from the selected client (`wlr-fwd kind`), not from
`SSH_CONNECTION`, which is stale in tmux panes.

- Local: wayprompt dialog (or the terminal).
- Remote with a terminal that the user sees: terminal confirmation.
- Remote without such a terminal (for example an agent in a tmux pane): sign without the hook
  dialog, and print a note and the commit details to stderr (git shows them only if signing
  fails). The forwarding agent's confirmation and the touch still apply. So only that agent may
  sign. The hook resolves `SSH_AUTH_SOCK` once, and refuses if it is not the `ssh-agent.sock` link
  (outside a plain ssh shell), if sshd does not serve the socket (the kernel gives the process
  that listens on it; a local agent signs without a confirmation), if the selection is no longer
  remote, or if the agent does not have the key. Then it runs `ssh-add -l` and `ssh-keygen -U`
  with the resolved socket and a copy of the public key, so that a later change of the selection
  or a key file on disk cannot sign in place of that agent. This machine cannot see which agent the
  other machine forwards: it relies on `sshx`, which forwards only the forwarding agent.
- None: fail at once with a message.

A terminal that the user sees is a pane of the tmux server in `TMUX`, the `SSH_TTY` or
`WLR_FWD_TTY` of the session, or a VT console. The hook compares these with its controlling
terminal. An agent harness such as agy runs each command on a terminal of its own, which the user
cannot type in, so a prompt there would wait without a limit. The hook cannot tell a harness from
another program, so it treats every terminal that is not in this list as hidden. So, while the selected
client is remote, a nested terminal (for example `:terminal` in Neovim, or zellij) gets only the
forwarding agent's confirmation. Without a dialog and without a terminal that the user sees, a
local or none selection fails at once.

If the agent does not have the key and `SSH_AUTH_SOCK` is not the `ssh-agent.sock` link (outside
a plain ssh shell), the hook names both paths. Such a process has an old environment, so its
request would go to the wrong machine.

### Claude Code sessions

The Claude Code daemon keeps the environment of the shell that started it, and gives it to each
background session without `SSH_CONNECTION`, `SSH_TTY`, or `TMUX`. When a plain `sshx` shell
starts the daemon, the sessions thus keep the forwarded agent of that one connection, while
`wlr-fwd kind`, and with it the commit hook, follows the selection. The commit hook can then ask on
one machine, and the ssh-agent on another. Also, the agent goes away when the connection closes.

A SessionStart hook (`wlr-fwd claude-session-start`, in `dotfiles/.claude/settings.json`) writes
exports to `CLAUDE_ENV_FILE`, which Claude Code sources before each Bash command: `SSH_AUTH_SOCK`
is `ssh-agent.sock` and `SSH_SK_HELPER` is `wlr-sk-helper`, as in tmux panes. If the session has no
`SSH_ASKPASS`, the hook takes the one of the service manager (environment.d), so that
`wlr-ssh-add` can ask for a passphrase. A session in a plain ssh shell (with `SSH_CONNECTION` and
without `TMUX`) keeps the agent of its connection, because `wlr-fwd kind` also uses that
connection for it.

### Sessions of the Hyperspace launcher

agy and Codex have no hook that can change the environment of their commands. Their sessions get
the environment of the Hyperspace launcher, which gets it from the service manager. A
`systemctl --user set-environment` value overrides environment.d, so the manager can keep an old
`SSH_AUTH_SOCK` until the next login. So the start script of the launcher
(`machines/hyperspace-launcher-start.bash`) runs `wlr-fwd ensure` and sets `SSH_AUTH_SOCK` to
`ssh-agent.sock` and `SSH_SK_HELPER` to `wlr-sk-helper` itself, on each host. The tmux server of
the launcher copies `SSH_AUTH_SOCK` from the launcher into each new session (`update-environment`).
A running session keeps its environment; it gets the links only when it starts again.

### One tmux server, started cleanly

`wlr-tmux-attach [new-session options]` is the entry point for terminals (`env.bash`), `sshen`,
and `moshen`. It finds tmux on `PATH` or in the Nix profile, writes the registration file, removes
per-connection variables from its environment, and runs `tmux new-session` with the options. When
no server runs, the server thus starts with a clean global environment. `wlr-ensure-tmux-running`
(niri startup) uses the same clean start.

tmux runs outside systemd, because without lingering the user manager would stop tmux at the last
logout.

`sshen` and `moshen` call `wlr-tmux-attach -A -s SESSION` by absolute path. `sshen` goes through
`sshx`, so it forwards the agent and pass-fwd too. `sshx` gets an `--exec COMMAND` option for this.

`sshx` takes the options of ssh, also after the host, as ssh does. A trailing remote command
(`sshx [options] [--] HOST COMMAND...`) gets the same forwarding as `--exec`. The words of the
command are joined with spaces, as ssh does, and the remote `sh` runs them with `eval` in a
subshell. For a trailing command, `sshx` adds no `-t`. The exit status is that of ssh, so 255
means that ssh could not connect.

### Chained connections

In tmux on a machine where the selected client is remote, `sshx` forwards `ssh-agent-fwd.sock` and
`gpg-fwd/HOST.sock`. ssh opens these links again for each request, so requests go to the machine
that is selected when the request occurs. pass-fwd on the user's machine shows the intermediate
machine as the source of the request.

### Connections back to the machine of the agent

`sshx` sends `WLR_FWD_ORIGIN`, the short name (`uname -n` without the domain, in lower case) of the
machine where the agent that it forwards is: this machine if the selected client is local, else
the origin of the selected client. `wlr-fwd` registers it with the session.

If the agent of the selection is on the destination HOST, a forward to HOST would send each agent
request from HOST back to HOST through the connections in both directions. Each ControlMaster on
the way then waits for the agent of HOST, and two selections that point at each other make a
master wait on itself. So `sshx` forwards `ssh-fwd/HOST.sock` (HOST as `ssh -G` gives it), and
`wlr-fwd` points that link at none while the origin of the selection is HOST. A master keeps the
link, so it follows later selections. `sshx` still sends `WLR_FWD_ORIGIN` (but no identity order)
in that case. On HOST, the session counts as local (see above), and its shell uses the local agent
of HOST as `SSH_AUTH_SOCK`.

The match uses names: the first label of the `ssh -G` host name against the short name of the
origin. An address or an alias with a different name does not match. Then the confirmation timeout
still limits a wait.

### Systemd environment import

Shells do not import into systemd or dbus. A per-connection variable (`SSH_AUTH_SOCK`,
`WLR_FWD_*`) in the manager would go to each service that starts later. Services get `PATH` and
the host-level variables (among them the `wlr-fwd` link in `SSH_AUTH_SOCK`) from environment.d,
and niri gets the environment of a login shell from its own wrapper. See
`docs/specs/2026-12-06-service-environment-design.md`.

## Limits

- On macOS, a client that does not come through `wlr-tmux-attach` counts as local.
- Selection follows tmux client activity and the input of `sshx` sessions. A graphical program on
  the tmux host uses the selected client's agent until a local terminal gets focus, or, while a
  watched session is selected, input.
- A selected `sshx` session holds focus events on the host until a local client has input. If the
  user goes back to the host and a program asks for the YubiKey before the user types in a local
  terminal, the request goes to the machine of the session.
- An `sshx` command without a terminal uses its own forwarded agent, but `pass` (through
  `~/.gnupg-fwd`) and the identity slots on the remote follow the remote's selection.
- A confirmation that nobody answers in time is a Deny, so the request fails and must be done
  again.
