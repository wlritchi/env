# Agent selection: SSH and GPG requests follow the active terminal

## Goal

- tmux starts on first use: from a terminal, from the niri startup, or from `sshen` or `moshen`.
- There is only one tmux server, except for servers that are started on purpose with `-L` or
  `-S`.
- If tmux already runs, a new terminal, `sshen`, and `moshen` attach to it correctly.
- An SSH, FIDO (U2F), or GPG request that needs the YubiKey goes to the machine that the user is
  at.
- Each machine caches passphrases and PINs as its agent configuration says.
- Known gap: mosh forwards no sockets. If the only connection to the user's machine is mosh,
  requests fail at once with a message.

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

- `client-attached`, `client-active`, and `client-focus-in` (`focus-events on`) select the client
  that caused the hook.
- `client-detached` selects the remaining client with the most recent activity, or local if no
  client remains. Clients of dead mosh sessions have old activity times, so they do not win.

A plain `sshx` shell (without tmux) is also a candidate. Its remote command registers the session
when it starts and removes the registration when it ends. Its activity time is its start time.

`wlr-fwd` finds out what a client has from the client's environment:

- No `SSH_CONNECTION`: local.
- `WLR_FWD_KIND=none` (set by `moshen`): none.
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

Destination constraints (`ssh-add -h`) cannot replace `-c`: ssh-agent refuses a constrained key
for signatures that are not SSH authentication, such as git signatures.

### Commit hook

The hook decides between local and remote from the selected client (`wlr-fwd kind`), not from
`SSH_CONNECTION`, which is stale in tmux panes.

- Local: wayprompt dialog (or the terminal).
- Remote with a terminal: terminal confirmation.
- Remote without a terminal (for example an agent in a tmux pane): sign without the hook dialog,
  and print a note. The forwarding agent's confirmation and the touch still apply.
- None: fail at once with a message.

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

### Chained connections

In tmux on a machine where the selected client is remote, `sshx` forwards `ssh-agent-fwd.sock` and
`gpg-fwd/HOST.sock`. ssh opens these links again for each request, so requests go to the machine
that is selected when the request occurs. pass-fwd on the user's machine shows the intermediate
machine as the source of the request.

### Systemd environment import

`env.bash` imports its environment into systemd and dbus only in a local shell outside tmux (in
practice, the login shell that starts niri). It leaves out `SSH_*`, `TMUX*`,
`GIT_CONFIG_*`, `PASSWORD_STORE_GPG_OPTS`, `WLR_FWD_*`, the shell reentrancy guards (`WLR_TMUX`,
`WLR_XONSH`, and others), and shell-internal variables.

## Limits

- On macOS, a client that does not come through `wlr-tmux-attach` counts as local.
- Selection follows tmux client activity. A graphical program on the tmux host uses the selected
  client's agent until a local terminal gets focus.
