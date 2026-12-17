import shutil
import subprocess
from pathlib import Path

import pytest

SHIM = Path(__file__).resolve().parents[1] / 'bin/shims/codex-voice-shim'
BASH = shutil.which('bash') or '/bin/bash'


@pytest.fixture
def commands(tmp_path: Path) -> Path:
    # Restrict PATH to the fixture, even on a machine with Codex installed.
    (tmp_path / 'bash').symlink_to(BASH)
    for name in ('hyperspace', 'codex', 'wlr-codex-voice', 'wlr-codex-input'):
        path = tmp_path / name
        path.write_text(
            f'#!{BASH}\n'
            'printf "%s\\n" "${0##*/}" "${HYPERSPACE_CODEX_BIN-unset}" "$@"\n'
        )
        path.chmod(0o755)
    return tmp_path


def launch(commands: Path, *args: str, **env: str) -> list[str]:
    return subprocess.check_output(  # noqa: S603
        [SHIM, *args],
        text=True,
        env={'PATH': str(commands), 'PIPEWIRE_REMOTE': 'fixture', **env},
    ).splitlines()


def test_voice_for_codex_and_attach(commands: Path) -> None:
    args = ['resume', '-C', 'some directory', 'thread']
    assert launch(commands, 'codex', *args) == ['wlr-codex-voice', 'unset', *args]
    attach = ['attach', '--new', '--harness', 'codex']
    assert launch(commands, 'hyperspace', *attach) == [
        'hyperspace',
        'wlr-codex-voice',
        *attach,
    ]
    assert launch(commands, 'hyperspace', 'launcher') == [
        'hyperspace',
        'unset',
        'launcher',
    ]
    assert launch(commands, 'hyperspace', 'attach', HYPERSPACE_CODEX_BIN='custom') == [
        'hyperspace',
        'custom',
        'attach',
    ]


@pytest.mark.parametrize('name', ['codex', 'wlr-codex-voice'])
def test_keep_harness_discovery_when_either_binary_is_missing(
    commands: Path, name: str
) -> None:
    binary = commands / name
    binary.chmod(0o644)
    expected = ['hyperspace', 'unset', 'attach']
    assert launch(commands, 'hyperspace', 'attach') == expected
    binary.unlink()
    assert launch(commands, 'hyperspace', 'attach') == expected


@pytest.mark.parametrize('ssh', ['', 'remote'])
def test_keyboard_only_without_audio(commands: Path, ssh: str) -> None:
    env = {
        'PIPEWIRE_REMOTE': '',
        'XDG_RUNTIME_DIR': str(commands),
        'SSH_CONNECTION': ssh,
    }
    assert launch(commands, 'codex', **env) == ['wlr-codex-input', 'unset']
    assert launch(commands, 'hyperspace', 'attach', **env) == [
        'hyperspace',
        'wlr-codex-input',
        'attach',
    ]


def test_remote_attach_by_absolute_path(commands: Path) -> None:
    # Emulate the SSH login shell reading env.bash before evaluating -c.
    startup = commands / 'startup'
    startup.write_text(
        f'unset BASH_ENV\nsource "{SHIM.parents[2]}/env.bash" >/dev/null\n'
    )
    result = subprocess.check_output(  # noqa: S603
        [
            BASH,
            '--noprofile',
            '-l',
            '-c',
            f'{commands}/hyperspace attach --no-remote id',
        ],
        env={
            'HOME': str(commands),
            'BASH_ENV': str(startup),
            'PATH': f'{commands}:/usr/bin:/bin',
            'SSH_CONNECTION': 'remote',
        },
        text=True,
    )
    assert result.splitlines() == [
        'hyperspace',
        'wlr-codex-input',
        'attach',
        '--no-remote',
        'id',
    ]
