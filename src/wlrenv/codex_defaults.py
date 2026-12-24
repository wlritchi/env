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

# Tables that defaults.toml replaces as a whole. Other tables can contain local
# trust records or plugin settings, so defaults.toml cannot set them.
OWNED_TABLES = frozenset({'otel'})


def apply_defaults(defaults_path: Path, path: Path) -> None:
    with defaults_path.open('rb') as source:
        defaults = tomllib.load(source)

    original = read_config(path)
    config = tomlkit.parse(original or b'')
    current = config.unwrap()
    changed = False
    for key, value in defaults.items():
        previous = current.get(key)
        if key in OWNED_TABLES:
            if not isinstance(value, dict) or not isinstance(
                previous, (dict, type(None))
            ):
                raise ValueError(f'{key}: must be a table')
        elif isinstance(value, (dict, list)) or isinstance(previous, (dict, list)):
            raise ValueError(f'{key}: only top-level scalar settings are supported')
        if type(previous) is not type(value) or previous != value:
            config[key] = value
            changed = True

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
        apply_defaults(source / 'defaults.toml', path.resolve())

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
