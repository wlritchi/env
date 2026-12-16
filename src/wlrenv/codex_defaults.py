"""Manage Codex settings and command rules without syncing local trust state."""

import os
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
    except (OSError, ValueError, RuntimeError, TOMLKitError) as exc:
        sys.exit(f'wlr-codex-defaults: cannot update {path}: {exc}')
