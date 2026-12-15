"""Manage top-level Codex settings without syncing machine-local trust state."""

import os
import sys
import tomllib
from pathlib import Path

import tomlkit
from tomlkit.exceptions import TOMLKitError

from wlrenv.config_file import read_config, replace_config


def apply_defaults(defaults_path: Path, path: Path) -> None:
    with defaults_path.open('rb') as source:
        defaults = tomllib.load(source)

    original = read_config(path)
    config = tomlkit.parse(original or b'')
    current = config.unwrap()
    changed = False
    for key, value in defaults.items():
        previous = current.get(key)
        # A whole table could contain local trust records or plugin settings.
        if isinstance(value, (dict, list)) or isinstance(previous, (dict, list)):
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
    home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
    path = home / 'config.toml'
    try:
        apply_defaults(Path(root) / 'config/codex/defaults.toml', path.resolve())
    except (OSError, ValueError, RuntimeError, TOMLKitError) as exc:
        sys.exit(f'wlr-codex-defaults: cannot update {path}: {exc}')
