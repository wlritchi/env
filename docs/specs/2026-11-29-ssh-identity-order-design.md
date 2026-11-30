# SSH identity order: the user's machine chooses the YubiKey

## Goal

- The user has two YubiKeys with different connectors (USB A and USB C), and uses the one that
  fits the machine that they are at. So each machine has a preferred order of the two keys.
  The order can also have other keys, for example a fingerprint key of that machine.
- ssh and git ask for the keys in the order of the machine that the user is at (the selected
  client, see `docs/specs/2026-11-29-agent-selection-design.md`). This also applies on a remote
  machine and in tmux panes.
- Nix configuration sets the order of each machine in one place. The private overlay sets it for
  each host.
- The managed `~/.ssh/config` sets the identities in the same way on all machines. Host-specific
  ssh configuration goes in a patch of `.ssh/config` in the private overlay, or in
  `~/.ssh/config.d/` if it is not tracked.
- No tool parses `IdentityFile` lines.

## Current state

- An untracked file on each machine, `~/.ssh/config.d/identities`, gives the order as
  `IdentityFile` lines.
- `wlr-ssh-add` finds the keys to load with awk on the `IdentityFile` lines of `~/.ssh/config`
  and `~/.ssh/config.d/*`. It ignores `Host` blocks and `Include`, so the location of a file
  decides whether its keys go into the agents.
- On a remote machine, ssh puts agent keys that match an `IdentityFile` first, in the order of
  the configuration. So the order of the remote machine applies, not the order of the user's
  machine.
- `sshx` sets `user.signingKey` through `GIT_CONFIG_*` to the first `IdentityFile` of the user's
  machine, if the remote has an identical `.pub` file. tmux removes `GIT_CONFIG_*`, so this
  reaches only plain `sshx` shells. In tmux panes, git uses the `user.signingKey` of the remote
  machine.

## Design

### The order of each machine

`machines/ssh-identities.nix` (imported from `machines/common.nix`) defines
`custom.ssh-identities.order`: a list of key paths without `.pub`, most preferred first. The
default is `[ ]`. If the list is not empty, the module writes `~/.config/wlrenv/ssh-identities`,
one path for each line, with `~` expanded.

The private overlay sets the option for each host in `private.nix`, for example:

```nix
custom.ssh-identities.order =
  if lib.elem hostname usbCHosts
  then [ "~/.ssh/id_usb_c" "~/.ssh/id_usb_a" ]
  else [ "~/.ssh/id_usb_a" "~/.ssh/id_usb_c" ];
```

Each key must have its `.pub` file. The private key file is optional: a key that is only in an
agent (for example Secretive on macOS) has only the `.pub` file.

### Identity files that follow the selected client

`wlr-fwd` keeps four identity slots in its state directory. Slot N is the files `identity-N` and
`identity-N.pub`. `apply` sets them for the selected client:

| File | Local client | Remote client with a list | Remote client without a list, or mosh |
| --- | --- | --- | --- |
| `identity-N.pub` | link to the `.pub` file of key N of the local order | file with key N of the client's list | link to the `.pub` file of key N of the local order |
| `identity-N` | link to the private key file of key N, if it exists | none | none |

For a remote client there is no private key file, so ssh and ssh-keygen can use the key only
through the agent. Thus a request from a remote session cannot ask for a touch on a YubiKey of
this machine (as with `wlr-sk-helper`). `apply` removes `identity-N` before it writes
`identity-N.pub`, so that the two files never belong to different keys.

"Remote client without a list" is a client from an older `sshx`, or from a machine with no
order. It keeps the current behavior: ssh asks the forwarded agent for the keys in the order of
this machine.

If a list has fewer than four keys, `apply` removes the files of the slots that are not used. If
it has more than four, `wlr-fwd` uses the first four and prints a warning.

`wlr-fwd ensure`, `session-start`, and `tmux-setup` also make `~/.ssh/wlr-fwd` a link to the
state directory. The state directory is different on each platform, and on macOS
`XDG_RUNTIME_DIR` is usually not set. ssh fails on an unset variable in `IdentityFile`, so the ssh
and git configuration use the path under `~/.ssh`.

`wlr-fwd ensure` also sets the slots again for the selected client. The Nix module runs it at
activation, so that a changed order applies at once.

### Sending the list over ssh

`sshx` gets the keys of the slots from `wlr-fwd identities`. On the user's machine, these are the
local order. On a chained connection, they are the list of the selected client. `wlr-fwd` keeps
the key type and the base64 field of each key, and removes the comment. If `sshx` forwards
an agent, its remote command exports the keys as `WLR_FWD_IDENTITIES` before
`wlr-fwd session-start` and before the `--exec` command. Commas separate the keys, and the value
is in single quotes. A newline would make bash quote the remote command as `$'...'`, which not
all login shells can read. Thus `wlr-tmux-attach` (through
`sshen`) and plain `sshx` sessions register it.

`wlr-fwd` adds `WLR_FWD_IDENTITIES` to the registration file and reads it in `describe_client`.
It uses only lines that match `^[A-Za-z0-9@.-]+ [A-Za-z0-9+/]+={0,2}$`, and ignores other lines.
`wlr_tmux_clean_env` and `wlr-fwd tmux-setup` remove the variable, as for `WLR_FWD_KIND`.
`wlr_env_name_is_local` already matches `WLR_FWD_*`.

### ssh configuration

The managed `dotfiles/.ssh/config` starts with:

```
IdentityFile ~/.ssh/wlr-fwd/identity-1
IdentityFile ~/.ssh/wlr-fwd/identity-2
IdentityFile ~/.ssh/wlr-fwd/identity-3
IdentityFile ~/.ssh/wlr-fwd/identity-4
Include ~/.ssh/config.d/*

Host *
    ...
```

ssh skips an `IdentityFile` that does not exist. It prints `no such identity` only if it gets to
that slot, after the keys before it failed. If only `identity-N.pub` exists, ssh uses the key from
the agent. `IdentityFile` values add up, so an `IdentityFile` in a host-specific
`Host` block comes after the slots.

`~/.ssh/config.d/identities` goes away.

### git

`config/git/common` sets `user.signingKey = ~/.ssh/wlr-fwd/identity-1.pub`. git expands `~` in
this value. `config/git/local.template` and the `~/.gitconfig` of each machine no longer set
`user.signingKey`, because the local file has priority over `common`.

`lib/git-ssh-sign.py` runs `wlr-fwd ensure` before it checks the key, so that the file exists on
a machine where nothing has made the links yet. `load_key` does not change: the public key is
`identity-1.pub`, and the private key is `identity-1`. For a local client, `identity-1` is a link
to the key file, which the signer gives to `wlr-ssh-add`. For a remote client, it does not exist,
and the signer checks the forwarded agent. If the agent does not have the key, the signer stops
with a message, for any key type: without a private key file, ssh-keygen cannot sign.

`sshx` no longer sets `GIT_CONFIG_*`.

### wlr-ssh-add

Without KEY, `wlr-ssh-add` loads the keys of `~/.config/wlrenv/ssh-identities` in that order. It
reads the order file, not the links, so the keys that it loads do not depend on the selected
client. The order of keys in an agent no longer matters, because ssh and git use the slots.

## Migration

Each machine needs these manual steps:

1. Set the order for the host in the private overlay, and run `wlr-nix-rebuild`.
2. Move other host-specific ssh configuration out of `~/.ssh/config.d/identities` (to a private
   overlay patch of `.ssh/config`, or to another file in `~/.ssh/config.d/`), and remove
   `~/.ssh/config.d/identities`.
3. Remove `user.signingKey` from `~/.gitconfig`.

A remote machine with an older `wlr-fwd` ignores `WLR_FWD_IDENTITIES`. A client with an older
`sshx` gets the "remote client without a list" behavior.

## Limits

- git signs only with the key in slot 1. If the user's machine has only another key, signing
  fails. ssh authentication tries the next slots.
- A plain `sshx` shell uses the identities of the selected client, not of its own connection.
  ssh configuration cannot take a value for each shell. `session-start` selects the session, but
  activity of another client can change the selection.
- A plain `ssh` connection (not `sshx`) sends no list, so the remote machine uses its own order.
- There are four slots.
- A key that only a separate agent holds (for example a TPM or Secure Enclave agent on Linux) is
  not in the local or forwarding ssh-agent, so ssh cannot use it through the slots. On macOS,
  Secretive is the local and the forwarding agent, so its keys work.

## Testing

- `tests/test_wlr_fwd.py`: the identity files for a local client, a remote client with a list, a
  remote client without a list, and a mosh client; rejected list lines; the registration of
  `WLR_FWD_IDENTITIES`.
- By hand, from a USB C machine and from a USB A machine: `sshx` to a remote, then in a tmux pane
  `ssh -v git@github.com` offers the key of the user's machine first, and a signed commit uses
  that key.
