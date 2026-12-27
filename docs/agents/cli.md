# Coding CLI configuration and telemetry

For plugin installation, status lines or service configuration, see
[Hyperspace and Subspace](sessions.md). For typing and dictation, see
[Codex input](codex-input.md).

## Claude Code

`programs.ccpatch.enable` in `machines/common.nix` installs patched `claude`,
`ccpatch` and `cc-openai-proxy` from the `ccpatch` flake input
(`github:wlritchi/ccpatch`). Update with
`nix flake update ccpatch && wlr-nix-rebuild`.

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
