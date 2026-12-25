import json
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from wlrenv import agy_defaults, codex_defaults
from wlrenv.hyperspace_statusline import statusline_command

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / 'test home'
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('PATH', '/usr/bin:/bin')
    path = home / '.local/bin/hyperspace'
    path.parent.mkdir(parents=True)
    path.write_text(
        f'#!{sys.executable}\n'
        'import json, sys\n'
        'from pathlib import Path\n'
        'assert not sys.stdin.read()\n'
        'Path(__file__).with_suffix(".json").write_text(json.dumps(sys.argv))\n'
    )
    path.chmod(0o755)
    return path


def test_probe_adapter(client: Path) -> None:
    expected = [str(client), 'statusline', '--harness', 'codex']
    assert statusline_command('codex') == expected
    assert json.loads(client.with_suffix('.json').read_text()) == expected


def test_unavailable_adapter(client: Path) -> None:
    client.write_text('#!/bin/sh\nexit 1\n')
    assert statusline_command('codex') is None
    client.unlink()
    assert statusline_command('agy') is None


def test_claude_widget(client: Path) -> None:
    layout = ROOT / 'dotfiles/.config/ccstatusline/settings.json'
    widget = json.loads(layout.read_text())['lines'][0][2]
    assert widget['preserveColors'] and widget['timeout'] == 3000
    command = ['/bin/sh', '-c', widget['commandPath']]
    subprocess.run(command, input=b'', check=True)  # noqa: S603
    assert json.loads(client.with_suffix('.json').read_text()) == [
        str(client),
        'statusline',
        '--harness',
        'claude-code',
    ]
    # Dotfiles can sync before the uv tool upgrade finishes.
    client.unlink()
    result = subprocess.run(command, input=b'', capture_output=True, check=True)  # noqa: S603
    assert not result.stdout and not result.stderr


def test_install_statuslines(client: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('WLR_ENV_PATH', str(ROOT))
    monkeypatch.delenv('CODEX_HOME', raising=False)
    codex = Path.home() / '.codex/config.toml'
    agy = Path.home() / '.gemini/antigravity-cli/settings.json'
    codex_defaults.main()
    agy_defaults.main()
    config = tomllib.loads(codex.read_text())
    assert config['tui']['status_line_provider'] == {
        'server': 'hyperspace_line',
        'tool': 'statusline',
    }
    assert config['tui']['status_line'] == [
        'model-with-reasoning',
        'current-dir',
        'context-used',
        'thread-name',
    ]
    assert config['mcp_servers']['hyperspace_line'] == {
        'command': str(client),
        'args': ['statusline', '--harness', 'codex'],
    }
    line = json.loads(agy.read_text())['statusLine']
    assert line['stack_with_default'] is True
    assert line['type'] == 'command'
    assert shlex.split(line['command']) == [
        str(client),
        'statusline',
        '--harness',
        'agy',
    ]
    before = codex.stat().st_ino, agy.stat().st_ino
    codex_defaults.main()
    agy_defaults.main()
    assert before == (codex.stat().st_ino, agy.stat().st_ino)


@pytest.mark.parametrize('items', [[], ['weekly-limit', 'model']])
def test_keep_codex_items(client: Path, items: list[str]) -> None:
    path = Path.home() / 'config.toml'
    path.write_text(
        f'[tui]\nstatus_line = {json.dumps(items)} # keep\n'
        '[tui.local]\nseen = true\n[mcp_servers.other]\ncommand = "other"\n'
    )
    codex_defaults.apply_defaults(
        ROOT / 'config/codex/defaults.toml', path, statusline_command('codex')
    )
    config = tomllib.loads(path.read_text())
    assert '# keep' in path.read_text()
    assert config['tui']['status_line'] == items
    assert config['tui']['local']['seen']
    assert set(config['mcp_servers']) == {'other', 'hyperspace_line'}


@pytest.mark.parametrize(
    'current',
    [
        '[tui]\nstatus_line_provider = { server = "local", tool = "foo" }\n',
        '[mcp_servers.hyperspace_line]\ncommand = "local"\n',
    ],
)
def test_keep_local_codex_provider(client: Path, current: str) -> None:
    path = Path.home() / 'config.toml'
    path.write_text(current)
    defaults = ROOT / 'config/codex/defaults.toml'
    codex_defaults.apply_defaults(defaults, path, statusline_command('codex'))
    assert tomllib.loads(path.read_text()) == tomllib.loads(
        defaults.read_text()
    ) | tomllib.loads(current)


def test_keep_local_agy_provider(client: Path) -> None:
    path = Path.home() / 'settings.json'
    custom = {'type': 'command', 'command': 'other', 'stack_with_default': False}
    path.write_text(json.dumps({'statusLine': custom}))
    agy_defaults.apply_defaults(
        ROOT / 'config/agy/settings.json', path, statusline_command('agy')
    )
    assert json.loads(path.read_text())['statusLine'] == custom
