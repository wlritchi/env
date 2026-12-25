"""Merge Antigravity CLI settings without syncing machine-local state.

agy replaces settings.json when it saves trusted folders or rules that the
user allows, so the file cannot be a linked dotfile.
"""

import json
import os
import shlex
import sys
from pathlib import Path

from wlrenv.config_file import read_config, replace_config
from wlrenv.hyperspace_statusline import statusline_command

type Json = bool | int | float | str | list[Json] | dict[str, Json] | None


def merge(current: dict[str, Json], defaults: dict[str, Json], where: str = '') -> bool:
    """Merge defaults into current and return True if current changed.

    Objects merge key by key. A list gets each missing item at its end, so
    entries that agy or the user added stay. Other values replace the value
    in current.
    """
    changed = False
    for key, value in defaults.items():
        name = f'{where}{key}'
        if key not in current:
            current[key] = type(value)() if isinstance(value, (dict, list)) else None
        previous = current[key]
        if isinstance(value, dict):
            if not isinstance(previous, dict):
                raise ValueError(f'{name}: expected an object')
            changed |= merge(previous, value, f'{name}.')
        elif isinstance(value, list):
            if not isinstance(previous, list):
                raise ValueError(f'{name}: expected a list')
            for item in value:
                if item not in previous:
                    previous.append(item)
                    changed = True
        elif isinstance(previous, (dict, list)):
            raise ValueError(f'{name}: expected a single value')
        elif type(previous) is not type(value) or previous != value:
            current[key] = value
            changed = True
    return changed


def apply_defaults(
    defaults_path: Path, path: Path, command: list[str] | None = None
) -> None:
    defaults = json.loads(defaults_path.read_bytes())
    original = read_config(path)
    settings = json.loads(original) if original and original.strip() else {}
    if not isinstance(settings, dict):
        raise ValueError('expected a JSON object')
    if command and 'statusLine' not in settings:
        defaults['statusLine'] = {
            'type': 'command',
            'command': shlex.join(command),
            'stack_with_default': True,
        }
    if merge(settings, defaults):
        content = json.dumps(settings, indent=2, ensure_ascii=False) + '\n'
        replace_config(path, original, content.encode(), 'wlr-agy-defaults')


def main() -> None:
    root = os.environ.get('WLR_ENV_PATH')
    if not root:
        sys.exit('wlr-agy-defaults: WLR_ENV_PATH is not set')
    path = Path.home() / '.gemini/antigravity-cli/settings.json'
    try:
        apply_defaults(
            Path(root) / 'config/agy/settings.json',
            path.resolve(),
            statusline_command('agy'),
        )
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(f'wlr-agy-defaults: cannot update {path}: {exc}')
