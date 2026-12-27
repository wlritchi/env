# Hyperspace and Subspace

## Hyperspace launcher

`machines/hyperspace-launcher.nix` runs `hyperspace launcher --stay` when
`custom.hyperspace-launcher.enable = true` (default off). The launcher uses
cached tokens without prompting. On SSH-only hosts, use the auto-detected
`~/.config/hyperspace/token` with mode 0600.

- Verify the GitHub `client-vX.Y.Z` tag for `hyperspace-client[codex]` in
  `machines/uv-tools.nix`. The launcher reloads `~/.local/bin/hyperspace` and
  updates the Codex plugin. [Codex and agy defaults](cli.md) probe it for
  `statusline` and preserve existing providers. Claude uses a ccstatusline widget.
- Set `launcher_claude_args` in `config.toml` (also for `launch` and `attach`).
  End with `--permission-mode auto` because the last option must not take a
  list. Pass relay variables via `launcher_env`, `launcher_secret_env`
  (`hyperspace secret set NAME`) or plugin options.
- Preserve `claude --bg` child daemons with `KillMode=process` or launchd's
  `AbandonProcessGroup`. For npm Codex, startup appends fnm's `aliases/default/bin`
  to PATH so Nix `claude` wins. Restart after the first `fnm default`.
  Startup points `SSH_AUTH_SOCK` and `SSH_SK_HELPER` at the [wlr-fwd links](ssh.md)
  because agy and Codex lack an env hook. See [attach wrappers](codex-input.md)
  for keyboard and voice input.

## Hyperspace server

**`~/.local/share/hyperspace` is the only copy of backed-up sessions.**
`machines/hyperspace-server.nix` runs the local server on `127.0.0.1:8139`
when `custom.hyperspace-server.enable = true` (default off). `wlr-update-locks`
moves the server release tag. `localModelDir = package.embeddingModel` loads
the model from the store. New upstream pins fail its build.

First start writes a workstation token to `tokenFile`
(`~/.config/hyperspace/local-token`). Set `url` and `token_file` in the client
`config.toml`. With `wakeTokenFile` it also creates a `wake` credential for a
Subspace webhook (`http://127.0.0.1:8139/v1/wake/{harness}`). To replace a
credential, use `hyperspace-revoke-credential`, delete the token file and restart.

## Subspace server and relays

`machines/subspace-server.nix` runs a local [Subspace](https://github.com/wlritchi/subspace)
server when `custom.subspace-server.enable = true` (default off). It gets
`GITHUB_TOKEN` from `gh auth token` unless `environmentFile` supplies it or
`githubTokenFromGh` is off. `wlr-update-locks` moves the pinned release tag.

- Without a URL, relays (plugin 1.3.0+) use `ws://127.0.0.1:8137` and
  `$SUBSPACE_DATA_DIR/token` (default `$XDG_DATA_HOME/subspace/token`).
- Remote servers use `server_url`/`SUBSPACE_WS_URL` and `token`/`SUBSPACE_TOKEN`
  (`/plugin configure subspace@subspace`). Codex and Antigravity CLI read
  `~/.config/subspace/config.toml` and a private `token` file next to it.
- `NOTIFICATIONS_*` and `~/.claude/notifications/token` are deprecated.
  Migrate old data with `subspace-migrate-from-notifications`.

## Subspace plugins

Configure Claude Code in `dotfiles/.claude/settings.json`. For Antigravity
CLI and Codex, `wlr-update-locks` tracks the separate `plugin-v` tags.
Home Manager links the marketplace under `~/.config/wlrenv/subspace-plugin/`.
After a rebuild, `hooks/post-upgrade` runs `wlr-subspace-plugins` for installed
CLIs. Run it manually after adding a CLI. Review the three Codex hooks once in
`/hooks`.
