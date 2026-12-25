"""Check the same uv executable used by the Hyperspace launcher."""

import subprocess
from pathlib import Path


def statusline_command(harness: str) -> list[str] | None:
    # Provider processes can have a much shorter PATH than a login shell.
    command = [
        str(Path.home() / '.local/bin/hyperspace'),
        'statusline',
        '--harness',
        harness,
    ]
    # EOF exits both the Codex MCP server and the single-line readers without
    # a state lookup. This checks the selected adapter (including the Codex
    # extra), even on hosts where the uv tool is disabled or out of date.
    try:
        subprocess.run(  # noqa: S603
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return command
