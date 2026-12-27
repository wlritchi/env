"""Manage Codex settings, hooks and command rules without syncing local trust state."""

import json
import os
import shlex
import sys
import tomllib
from pathlib import Path

import tomlkit
from tomlkit.exceptions import TOMLKitError

from wlrenv.config_file import read_config, replace_config
from wlrenv.hyperspace_statusline import statusline_command

# Only these tables can be replaced wholesale. Keep trust and plugin state local.
OWNED_TABLES = frozenset({'otel'})


def seed_memories(config: tomlkit.TOMLDocument, defaults: object) -> bool:
    """Keep explicit feature choices, including the old memory_tool spelling."""
    if (
        not isinstance(defaults, dict)
        or set(defaults) != {'memories'}
        or not isinstance(defaults['memories'], bool)
    ):
        raise ValueError('expected only a boolean features.memories default')
    features = config.get('features', {})
    memories = config.get('memories', {})
    if not isinstance(features, dict) or not isinstance(memories, dict):
        raise ValueError('features and memories must be tables')
    # generate_memories=false excludes new threads, but enabling the feature
    # could still start a background pass over older ones.
    if (
        'memories' in features
        or 'memory_tool' in features
        or memories.get('generate_memories') is False
    ):
        return False
    config.setdefault('features', tomlkit.table())['memories'] = defaults['memories']
    return True


def add_statusline(config: tomlkit.TOMLDocument, command: list[str]) -> bool:
    """Seed a footer once. Keep local provider choices, MCP servers and fields."""
    tui = config.get('tui', {})
    servers = config.get('mcp_servers', {})
    if not isinstance(tui, dict) or not isinstance(servers, dict):
        raise ValueError('tui and mcp_servers must be tables')
    name = 'hyperspace_line'
    if 'status_line_provider' in tui or name in servers:
        return False

    config.setdefault('mcp_servers', tomlkit.table())[name] = {
        'command': command[0],
        'args': command[1:],
    }
    provider = tomlkit.inline_table()
    provider.update({'server': name, 'tool': 'statusline'})
    tui = config.setdefault('tui', tomlkit.table())
    tui['status_line_provider'] = provider
    tui.setdefault(
        'status_line',
        ['model-with-reasoning', 'current-dir', 'context-used', 'thread-name'],
    )
    return True


def apply_defaults(
    defaults_path: Path, path: Path, command: list[str] | None = None
) -> None:
    with defaults_path.open('rb') as source:
        defaults = tomllib.load(source)

    original = read_config(path)
    config = tomlkit.parse(original or b'')
    current = config.unwrap()
    changed = False
    for key, value in defaults.items():
        previous = current.get(key)
        if key == 'features':
            changed |= seed_memories(config, value)
            continue
        if key in OWNED_TABLES:
            if not isinstance(value, dict) or not isinstance(
                previous, (dict, type(None))
            ):
                raise ValueError(f'{key}: must be a table')
        elif isinstance(value, (dict, list)) or isinstance(previous, (dict, list)):
            raise ValueError(f'{key}: expected a top-level scalar setting')
        if type(previous) is not type(value) or previous != value:
            config[key] = value
            changed = True

    if command:
        changed |= add_statusline(config, command)
    if changed:
        replace_config(
            path, original, config.as_string().encode(), 'wlr-codex-defaults'
        )


def install_model_hooks(script: Path, path: Path) -> None:
    """Append to preserve the indices Codex uses for existing hook approvals."""
    original = read_config(path)
    config = json.loads(original or b'{}')
    if not isinstance(config, dict) or not isinstance(
        config.setdefault('hooks', {}), dict
    ):
        raise ValueError('expected a JSON object with a hooks object')
    command = f'python3 -IS {shlex.quote(str(script))}'
    group = {'hooks': [{'type': 'command', 'command': command}]}
    changed = False
    for event in ('SessionStart', 'SubagentStart', 'UserPromptSubmit', 'PostToolUse'):
        groups = config['hooks'].setdefault(event, [])
        if not isinstance(groups, list):
            raise ValueError(f'hooks.{event}: expected a list')
        if group not in groups:
            groups.append(group)
            changed = True
    if changed:
        content = json.dumps(config, indent=2, ensure_ascii=False) + '\n'
        replace_config(path, original, content.encode(), 'wlr-codex-defaults')


def main() -> None:
    root = os.environ.get('WLR_ENV_PATH')
    if not root:
        sys.exit('wlr-codex-defaults: WLR_ENV_PATH is not set')
    source = Path(root) / 'config/codex'
    home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
    path = home / 'config.toml'
    try:
        apply_defaults(
            source / 'defaults.toml', path.resolve(), statusline_command('codex')
        )

        # Codex skips symlinked rules at startup and writes its own default.rules.
        path = home / 'rules/wlrenv.rules'
        rules = (source / 'wlrenv.rules').read_bytes()
        original = read_config(path)
        if path.is_symlink() or original != rules:
            replace_config(path, original, rules, 'wlr-codex-defaults')

        path = home / 'hooks.json'
        install_model_hooks(Path(root) / 'lib/codex-model.py', path.resolve())
    except (OSError, ValueError, RuntimeError, TOMLKitError) as exc:
        sys.exit(f'wlr-codex-defaults: cannot update {path}: {exc}')
