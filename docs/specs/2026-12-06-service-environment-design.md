# Service environment: user services get a defined environment, not the environment of a shell

## Goal

- On each Linux host type, a systemd user service that starts at boot (with linger) and one that
  restarts after a login get the same PATH and host-level variables.
- No service gets per-shell, per-worktree, or temporary-build variables (`XONSH_*`, the
  `WLR_ENV_PATH` of a worktree, a venv or an fnm directory in `PATH`).
- Services that run programs from the Nix profile, `~/.local/bin`, or the wlrenv `bin/`
  directories find them without an import from a shell.
- The graphical session (niri and the programs that it starts) keeps the environment of a login
  shell.

## Problems before

- `env.bash` copied its whole environment into the user manager and dbus
  (`dbus-update-activation-environment --systemd`). First each interactive local shell outside
  tmux did this, and then only the autologin shell (`WLR_FIRST_SHELL`).
- `niri-session` runs `systemctl --user import-environment` with no names, and
  `dbus-update-activation-environment --all`. It runs itself again through a login shell, so it
  imports the whole environment of `env.bash`, with the fnm directory of that shell in `PATH`.
- The manager never removes an imported variable. With linger, a bad import stays until a reboot.
  Services that start at boot get only environment.d and their unit settings, so they get a
  different `PATH` from services that restart after a login.
- Hosts with no graphical session (ssh or mosh only) import nothing, so their services have the
  default `PATH` of the manager (`/usr/local/bin:/usr/bin`).

## Host types

1. greetd autologin runs `~/.initial-session` (private overlay), which sets `WLR_FIRST_SHELL` and
   starts a login bash. `env.bash` execs `autorun/$HOSTNAME`, which starts niri (manzanate,
   amygdalin). manzanate lingers.
2. Headless, reached with ssh or mosh, often through `sshen` or `moshen` into tmux (boron).
3. As 2, but the user sometimes starts niri from a terminal (neon; it also has an autorun).
4. Multi-user, with home directories that are encrypted and decrypt at the first graphical login
   (acetylene). The user lingers. PAM decrypts the home, and a hook then starts the user manager
   again, so that the manager reads `~/.config` after the decryption.
5. macOS: no systemd. launchd agents set their own `PATH` (for example
   `machines/hyperspace-launcher-start.bash`). Not in the scope of this design.

## Design

### PATH from environment.d

`machines/service-env.nix` (Linux) sets `PATH` in `systemd.user.sessionVariables`, which
home-manager writes to `~/.config/environment.d/10-home-manager.conf`:

```
PATH=<profileDirectory>/bin:/nix/var/nix/profiles/default/bin:~/.local/bin:~/.cargo/bin:<wlrenv bin dirs>:${PATH}
```

- The wlrenv directories are the subdirectories of `bin/`, the same ones that `env.bash` adds.
  They are listed at evaluation time from the flake source and point into the checkout
  (`~/.wlrenv/bin/NAME`). A new directory needs a rebuild, which `wlr-update` does.
- The option `custom.service-env.path` holds the list, so the private overlay can add directories.
- The environment.d generator runs when the manager starts and at each `daemon-reload`. It
  expands `${PATH}` to the default `PATH` of the manager each time, so a reload does not add the
  directories again, and a variable removed from the file goes away at the next reload.
- No fnm, mise, or venv directories: they belong to shells.

The other host-level variables were already in environment.d: `SSH_AUTH_SOCK` and `SSH_ASKPASS`
(`machines/yubikey-desktop.nix`) and `LOCALE_ARCHIVE_2_27` (home-manager).

### Nothing imports PATH

An imported variable overrides the environment.d value of the same name for each service that
starts after the import. So nothing in this repository imports `PATH`, or a whole environment:

- `env.bash` does not import into systemd or dbus. It still copies the host variables into a
  running tmux server (`wlr_push_tmux_host_env` in `lib/wlr-tmux.bash`), as
  `docs/specs/2026-11-29-tmux-first-use-design.md` says.
- `bin/wayland/wlr-niri-session` replaces `niri-session`. It does the same steps (refuse to start
  a second session, `reset-failed`, `start --wait niri.service`, then `niri-shutdown.target`), but
  imports only the logind variables of the login (`XDG_SESSION_ID`, `XDG_SEAT`, `XDG_VTNR`,
  `XDG_SESSION_CLASS`), which niri needs to take the seat. When niri stops, it unsets these and
  the variables that niri imports, so that a lingering manager does not keep the values of an old
  session. The autorun scripts call it. `bin/wayland/niri-session` shadows the distro command in
  shells and calls it, for a start from a terminal (neon).
- `niri --session` imports only the variables of its session (`WAYLAND_DISPLAY`, `NIRI_SOCKET`,
  `XDG_CURRENT_DESKTOP`, and `DISPLAY` with xwayland-satellite). Services that need the graphical
  session bind to `graphical-session.target` and get these.
- `xorg/xsession.sh` imports only `DBUS_SESSION_BUS_ADDRESS`.

### The graphical session

niri passes its environment to each program that it starts: binds, `spawn-at-startup`, fuzzel,
and the terminals. These programs need more than services do: `XDG_DATA_DIRS` with the Nix share
directory (fuzzel lists the Nix applications from it), `MOZ_ENABLE_WAYLAND`, `EDITOR`,
`NIX_SSL_CERT_FILE`, and the variables of `/etc/profile.d` (for example the opencascade `CSF_*`
variables that FreeCAD reads).

`machines/service-env.nix` adds a drop-in, `~/.config/systemd/user/niri.service.d/50-wlrenv.conf`,
that starts niri through `bin/wayland/wlr-niri-exec`. The wrapper runs `wlr_canonical_env --login`
(`lib/wlr-tmux.bash`): a new bash reads `/etc/profile`, then `env.bash` in env-only mode, and
prints the variables without the local ones (`wlr_tmux_name_is_local`) and without the fnm entry
of `PATH`. The wrapper exports them and execs niri in the same process, so the notify socket of
the `Type=notify` service still works. If the library cannot load, niri starts without these
variables.

`wlr-tmux-on-start` uses the same function (without `--login`) for the global environment of
tmux. So the desktop and tmux get the same environment, and the manager keeps only environment.d.

### Linger and encrypted homes

- A lingering manager reads environment.d when it starts and at each `daemon-reload`. Since
  nothing imports `PATH`, its services have the same `PATH` before and after a login.
- On acetylene, the manager starts again after PAM decrypts the home, so it reads the unit files
  and environment.d of the decrypted home. A manager that starts before the decryption and is not
  started again sees neither the units nor environment.d until a `daemon-reload`.
- home-manager does not reload the manager when only environment.d changes. A change takes effect
  at the next `daemon-reload` (for example from a later switch that changes a unit) or manager
  start.

## Migration

A lingering manager keeps the variables that the old imports pushed. Unset the ones that came from
a shell; for example on manzanate, after the rebuild:

```
systemctl --user daemon-reload
systemctl --user unset-environment PATH FNM_DIR FNM_MULTISHELL_PATH ...  # the shell variables
```

Unsetting an imported `PATH` makes the environment.d value visible again. Running services keep
their environment until they restart.

## Limits

- `custom.service-env.path` is a fixed list. A service that needs a tool from a shell-only manager
  (fnm, mise, a venv) must set its own `PATH` or call the tool by its full path.
- A tool that is not part of this repository can still import `PATH` (for example the session
  startup of a desktop such as GNOME or KDE). It then overrides the environment.d value until the
  manager restarts.
