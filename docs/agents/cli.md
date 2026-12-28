# Coding CLI configuration and telemetry

For plugin installation, status lines or service configuration, see
[Hyperspace and Subspace](sessions.md). For typing and dictation, see
[Codex input](codex-input.md).

## Claude Code

Both workstation platforms import `machines/common.nix`. It selects
`programs.ccpatch.flavor = "stock"` by default for native Anthropic access.
Use agy or Codex for other models. The wrapper adds the ccpatch mods through
`CLAUDE_CODE_PLUGIN_DIRS`. Home Manager installs `ccpatch` and
`cc-openai-proxy` too, but leaves the proxy service off. Keep both Claude
package names in the Home Manager unfree predicate for rollback.

### Voice calls under niri

Voice calls refuse spoken requests ("can't tell whether this computer is locked")
unless Claude Code recognizes the desktop. On manzanate,
`patches/host/manzanate/.claude/settings.json.patch` sets
`XDG_CURRENT_DESKTOP=GNOME` in the settings `env`. Only use this on a host where
logind's `LockedHint` follows the screen lock. Setting it on the Hyperspace
launcher does not work, because the Claude daemon does not pass it to background
workers. Hooks and MCP servers inherit `GNOME`. Bash tool commands get the real
value back from `lib/wlr-tmux-env.bash` while tmux runs.

### Warning before a silent voice call ends

The voice service ends a call about 10 minutes after the last speech, with no
audio cue. `machines/voice-call-watch.nix` (option `custom.voice-call-watch`,
Linux only) runs `src/wlrenv/voice_call_watch.py`. It plays a chime after
9 minutes of silence, and a different sound when a call times out or loses its
connection. The sounds go to the output that the call uses, never to a default
output. It reads internal formats of Claude Code (the `--voice-call-helper`
process, `~/.claude/sessions/PID.json` and `voice_call_talk` transcript lines).
If the sounds stop after an update, check these first, then
`journalctl --user -u voice-call-watch`.

### Test a local ccpatch revision

From the review worktree, set `CCPATCH_SRC` to a clean local ccpatch checkout
at the reviewed commit. Build the package selected by Home Manager on each
native host (x86_64-linux, aarch64-linux, aarch64-darwin). This bypasses the
old pin for this build only and does not activate a generation.

```bash
set -euo pipefail
src=$(git -C "$CCPATCH_SRC" rev-parse --show-toplevel)
rev=$(git -C "$src" rev-parse HEAD)
pkg=$(NIX_SYSTEM= NIX_HOSTNAME=default nix build --impure --no-write-lock-file \
    --override-input ccpatch "git+file://$src?rev=$rev" \
    --no-link --print-out-paths .#homeConfigurations.default.config.programs.ccpatch.package)
(cd "$src" && CCPATCH_STOCK_CLAUDE="$pkg/bin/claude" uv run --frozen pytest \
    tests/ccpatch/test_thinking_display.py tests/ccpatch/test_mods_plugin.py \
    tests/ccpatch/test_stock_background.py)
```

The ccpatch README describes these fake-key, loopback checks. The background
test uses a fixture plugin. Also check [Subspace delivery](sessions.md#claude-launcher-transition)
with the actual plugin. Evaluation alone cannot check either worker. Only
run `nix flake update ccpatch` after the reviewed revision is available from
the GitHub input. Check the resolved revision before rollout.

### Rollback

Keep the previous generation and private launcher settings. After draining
jobs as for the [transition](sessions.md#claude-launcher-transition), restore
that generation or set `programs.ccpatch.flavor = "patched";` in a host
module. This selects 2.1.337 and defaults `programs.ccpatch.proxy.enable` to
true. Restore any previous proxy overrides, environment and launcher arguments.
Start a fresh daemon through the restored wrapper and verify a new session
before resuming old work. Package rollback does not convert transcripts.

## Codex

`wlr-codex-defaults` syncs scalars and the entire `otel` table from
`config/codex/defaults.toml` to `${CODEX_HOME:-~/.codex}/config.toml`.
It seeds `features.memories` unless already set or generation is disabled.
Keep memories, trust and plugin state local.

Codex skips symlinks in `rules/`, so the command copies
`config/codex/wlrenv.rules` there. It appends `lib/codex-model.py` to
`hooks.json` to report the model for `patches/global/.codex/AGENTS.md.patch`.
Review the hook in `/hooks`.

## Antigravity CLI (agy)

`wlr-agy-defaults` merges `config/agy/settings.json` into
`~/.gemini/antigravity-cli/settings.json`. agy replaces this file, breaking
symlinks, and writes `trustedWorkspaces` and allowed rules there. Keep it out
of dotfile sync. Objects merge by key, lists gain missing items and other
values are replaced. Removing a managed item leaves the local value intact.

For example, `mcp(subspace_subspace/*)` in `permissions.allow` lets unattended
sessions use Subspace. Check the `CLI settings initialized: permissions=` line
in `~/.gemini/antigravity-cli/cli.log`.

## LLM usage telemetry

Claude Code (`dotfiles/.claude/settings.json` env), Codex (`[otel]` in
`config/codex/defaults.toml`) and agy send usage to `https://otel.wlritchi.com`
for the LLM cost dashboard in flux-sh (`monitoring/otel-collector`). The
collector accepts OTLP/HTTP logs and metrics only. Traces are unsupported.

agy reads only `ANTIGRAVITY_OTEL_*` variables. Its settings.json has no env
key. Keep the lists in `env` (shells) and `machines/llm-telemetry.nix`
(user services via environment.d and the macOS Hyperspace launcher) identical.
