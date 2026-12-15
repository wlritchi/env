"""Replace a config file that its program can also write."""

import os
import tempfile
from pathlib import Path


def read_config(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def replace_config(
    path: Path, original: bytes | None, content: bytes, retry: str
) -> None:
    """Write content to path if path still contains original.

    The program can save its own settings while an upgrade runs. If path
    changed, raise RuntimeError that tells the user to run the command
    named by retry again.
    """
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete_on_close=False) as tmp:
        tmp.write(content)
        tmp.close()
        if read_config(path) != original:
            raise RuntimeError(f'config changed during update, retry {retry}')
        os.replace(tmp.name, path)
