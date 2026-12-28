# Desktop applications

## niri

Mouse bindings match modifiers exactly. Keep all 32 `Mod+…+MouseLeft` combinations
in the shared config to suppress window dragging with extra modifiers. Validate
the [rendered config](dotfiles.md) with `niri validate`. For startup, see the
[login environment](environment.md).

On manzanate, the niri host patch starts `swayidle` to run `swaylock -f` before each
sleep and on `loginctl lock-session`. It has no idle timeout. niri starts it only at
login, so a config reload does not apply a change to that line.

`dotfiles/.config/swaylock/config` has the same colors as the i3lock command in
`xorg/xsession.sh`. Change both together. To check it without locking the screen, run
`swaylock -d -C FILE` with `WAYLAND_DISPLAY` set to a name that does not exist.

`machines/niri-spacer.nix` is Linux-only and off by default. On amygdalin,
`custom.niri-spacer.enable = true`. The niri config starts the spacer only
when it is on PATH. See [Rust utilities](../../rust-utils/AGENTS.md) for builds.

## LibreWolf

`machines/librewolf.nix` manages profile, preferences and extensions on Linux.
It is off by default and uses the distro package. LibreWolf 161 uses
`~/.config/librewolf/librewolf` if `~/.librewolf/profiles.ini` is missing.

The distro package reads policies only from `/etc/librewolf/policies/policies.json`.
On rebuild, `machines/librewolf-extension.nix` merges policies into
`~/.librewolf/policies/policies.json` and reminds the user to run
`sudo ln -sf ~/.librewolf/policies/policies.json /etc/librewolf/policies/policies.json`
once.

## FreeCAD

Set preferences in `_WLR_SETTINGS` in
`dotfiles/.local/share/FreeCAD/v1-1/Mod/WlrPrefs/Init.py`. FreeCAD overwrites
`user.cfg` on exit. It runs `Init.py` with `exec()` and separate globals and
locals, so functions there cannot see module-level names.

Put shortcuts under `BaseApp/Preferences/Shortcut`. `Shortcut/Settings` holds
settings like `ShortcutTimeout`. In Sketcher, pressing Delete always deletes
the selection because Sketcher intercepts the key in its own event filter.

Test against a copy of `user.cfg` using `freecadcmd --user-cfg COPY -c ...` or
`QT_QPA_PLATFORM=offscreen freecad --user-cfg COPY script.py`. For GUI tests,
write results to a file and call `os._exit(0)`. The GUI ignores `--module-path`
and loads only the linked add-on from main.

## mpv

`dotfiles/.config/mpv/scripts/sponsorblock_minimal.lua` is an unmodified copy of
<https://codeberg.org/jouni/mpv_sponsorblock_minimal> at commit `8f4b186d6ea4`. Put
local changes in `patches/global/.config/mpv/scripts/sponsorblock_minimal.lua.patch`.
To update, replace the copy, change the commit here and run `wlr-verify-patches`.

The patch finds the video ID in the `title (ID).ext` names that
`dotfiles/.config/yt-dlp/config` produces. Change both together.
