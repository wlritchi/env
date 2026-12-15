"""Manage top-level Codex settings without syncing machine-local trust state."""

import os
import sys
import tempfile
import tomllib
from pathlib import Path

import tomlkit
from tomlkit.exceptions import TOMLKitError


def read_config(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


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

    if not changed:
        return

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete_on_close=False) as tmp:
        tmp.write(config.as_string().encode())
        tmp.close()
        # Codex can save new trust decisions while an upgrade is running.
        if read_config(path) != original:
            raise RuntimeError('config changed during update, retry wlr-codex-defaults')
        os.replace(tmp.name, path)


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
