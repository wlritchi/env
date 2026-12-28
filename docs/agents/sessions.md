# Hyperspace and Subspace

## Hyperspace launcher

`machines/hyperspace-launcher.nix` runs `hyperspace launcher --stay` when
`custom.hyperspace-launcher.enable = true` (default off). The launcher uses
cached tokens without prompting. On SSH-only hosts, use the auto-detected
`~/.config/hyperspace/token` with mode 0600.
`custom.hyperspace-launcher.resumeHeld = true` adds `--resume-held`. The launcher
then resumes sessions that were working or waited for a local event, after each
boot and when their process dies. Only manzanate sets it. No other tool may
resume sessions on such a host, or a session can run twice.

- Verify the GitHub `client-vX.Y.Z` tag for `hyperspace-client[codex]` in
  `machines/uv-tools.nix`. The launcher reloads `~/.local/bin/hyperspace` and
  updates the Codex plugin. [Codex and agy defaults](cli.md) probe it for
  `statusline` and preserve existing providers. Claude uses a ccstatusline widget.
- Set `launcher_claude_args = ["--permission-mode", "auto"]` at the top of
  the private `~/.config/hyperspace/config.toml`. Keep a non-list option last
  so Claude cannot consume the initial prompt as an option value. The client
  reads this for new jobs, including those started from launch and attach.
  Check for higher-priority `HYPERSPACE_CLAUDE_CODE_ARGS`,
  `HYPERSPACE_LAUNCHER_CLAUDE_ARGS` or `[harness.claude-code].args` settings.
- Preserve `claude --bg` child daemons with `KillMode=process` or launchd's
  `AbandonProcessGroup`. For npm Codex, startup appends fnm's `aliases/default/bin`
  to PATH so Nix `claude` wins. Restart after the first `fnm default`.
  Startup points `SSH_AUTH_SOCK` and `SSH_SK_HELPER` at the [wlr-fwd links](ssh.md)
  because agy and Codex lack an env hook. See [attach wrappers](codex-input.md)
  for keyboard and voice input.

### Claude launcher transition

The shared Claude settings enable `subspace@subspace` from the auto-updating
GitHub marketplace. The Home Manager marketplace link for Codex and agy
does not select Claude's plugin version. Check the installed plugin for
`hooks/register.ts` and its hooks manifest. The plugin's MCP relay reads
private connection options through `.mcp.json`. A background worker can
drop launcher environment variables. Check the relay's URL and credential
**sources** without logging their values.

Remove the pair `--dangerously-load-development-channels`,
`plugin:subspace@subspace` from the private launcher arguments. The mod then
polls the relay and submits visible prompts. For [rollback](cli.md#rollback),
restore that pair immediately before `--permission-mode auto`.

1. Before rollout, test the [selected package](cli.md#test-a-local-ccpatch-revision)
   with a disposable home, config and runtime directory, fake keys and loopback
   API and WebSocket servers. Check a fresh background job, its transcript,
   the mock request's auto safeguards and ccpatch tool, the relay ack and
   the visible prompt in `claude attach`. Stop the test job and wait for both
   stopped state and worker exit before resuming, or Claude can fork a copy.
   Verify the same session ID, both prompts and auto mode after resume.
   Allow for the relay's 30-second hold.
2. Once approved, pause new launches and wakes, drain workers and back up
   transcripts, job state and worktrees. A launcher restart leaves Claude's
   daemon alive. Retire the idle daemon, switch package and private settings
   together, then restart the launcher to reread its config. Start a fresh
   job through the selected profile wrapper. Keep automatic resumes paused
   until the saved jobs have been checked.
3. Check `jobs/<job>/state.json` under the Claude config directory for old
   `respawnFlags` and `providerEnv` overrides without printing secrets.
   A bare resume can reuse saved flags.
   Hyperspace client 0.45.0 normally recreates stopped non-worktree jobs from
   transcripts. For worktree jobs it merges options and retains omitted flags.
   Hold affected jobs for individual review. Preserve their worktrees and
   finish them on the previous setup or continue in a fresh job. Do not
   bulk-edit state or force-remove jobs. Recheck flags on rollback too.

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

### Hyperspace request replies

A relay delivers saved replies only if `SUBSPACE_HYPERSPACE_CLI` has the path of
the Hyperspace client, absolute or starting with `~/`. Three places set it:

- Claude Code: `dotfiles/.claude/settings.json`, with one `~/` value for Linux
  and macOS, because settings do not expand `$HOME`. A plugin older than
  `plugin-v2.6.0` ignores a `~/` value, and its replies stay pending.
- Shells: `env`.
- User services: `machines/hyperspace-launcher.nix`.

A relay reads the value when it starts. Restart open sessions and the Codex
daemon after a change.

- Codex relays get the environment of the daemon (plugin 2.5.2+). Do not run
  `codex app-server daemon restart` from an agent session, because the daemon
  then keeps the variables of that session. Use the launcher's environment.
- agy sessions get the environment of the `tmux -L hyperspace` server, which is
  that of the client that started it. An old shell can start it without the
  value. Check `/proc/PID/environ` of the relay, not of the launcher.
- Codex unloads a thread 60 seconds after its last client leaves. A thread
  resumed with no prompt has no relay until its first turn.
- GitHub gets Subspace tags from a Forgejo push mirror every 8 hours. Until
  then, test a tag with `--override-input subspace-plugin` and a local checkout.

## Subspace plugins

Configure Claude Code in `dotfiles/.claude/settings.json`. For Antigravity
CLI and Codex, `wlr-update-locks` tracks the separate `plugin-v` tags.
Home Manager links the marketplace under `~/.config/wlrenv/subspace-plugin/`.
After a rebuild, `hooks/post-upgrade` runs `wlr-subspace-plugins` for installed
CLIs. Run it manually after adding a CLI. Review the three Codex hooks once in
`/hooks`.
