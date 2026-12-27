# Hourly updates

## wlrenv and dotfiles

Shell startup never updates. `machines/wlr-update.nix` enables hourly
`wlr-update --auto` by default via `bin/meta/wlr-update-service` with a clean
environment from `wlr-service-exec`. Disable with `custom.wlr-update.enable = false`.
Keep Nix store paths out of the unit or launch agent so `home-manager switch`
cannot restart it mid-switch.

Auto runs never prompt, sign or use sudo. When `WLR_UPDATE_AUTO` is set, hooks
defer work via `$WLR_UPDATE_DEFER_FILE`. Hooks run again whenever checkouts
differ from `applied`.

For a `[wlr-update]` marker in the prompt or tmux, run `wlr-update --status`.
Drift, rebases, sync decisions and `darwin-rebuild` can be pending. Inspect
`~/.local/state/wlrenv/update/pending` and `auto.log` alongside it.
Interactive `wlr-update` resolves these items. It [reconciles dotfiles](dotfiles.md)
before pulling and rebases local commits onto upstream. See the
[background update design](../specs/2026-12-06-background-updates-design.md).

## Other Git repositories

`machines/git-fastforward.nix` enables hourly `wlr-git-fastforward` by default.
It visits `maintenance.repo`, fetches without `+` (fast-forwards only), then
advances branches and clean worktrees to their upstream. It skips repositories
with `wlrenv.autoFastForward=false` and both wlrenv repositories. Only
`wlr-update` advances their `origin/main` after signature verification.
No hooks run. SSH remotes that need a prompt fail. See the
[Git fast-forward design](../specs/2026-12-21-git-fastforward-design.md).
