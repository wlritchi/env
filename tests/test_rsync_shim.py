import subprocess
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from types import ModuleType

import pytest

SHIM = Path(__file__).resolve().parents[1] / 'bin/shims/rsync-shim'
RSYNC = Path('/usr/bin/rsync')


def load_shim() -> ModuleType:
    loader = SourceFileLoader('rsync_shim', str(SHIM))
    spec = spec_from_loader('rsync_shim', loader)
    assert spec is not None
    module = module_from_spec(spec)
    loader.exec_module(module)
    return module


shim = load_shim()


def run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [SHIM, *args], capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize(
    ('args', 'expected'),
    [
        (['-acvP', 'a', 'b'], {'-a', '-c', '-v', '-P'}),
        (['--checksum', '--partial-dir=x'], {'--checksum', '--partial-dir'}),
        # Option values are not options, attached or separate.
        (['-avessh -P', 'a'], {'-a', '-v', '-e'}),
        (['-af', '- Pictures/', 'a'], {'-a', '-f'}),
        (['-e', 'ssh -c aes', '-a'], {'-e', '-a'}),
        (['-a', '--', '-cP'], {'-a'}),
    ],
)
def test_option_names(args: list[str], expected: set[str]) -> None:
    assert shim.option_names(args) == expected


@pytest.mark.parametrize(
    'args',
    [
        ['-acvP', 'src/', 'dst/'],
        ['-ac', '--partial', 'src/', 'dst/'],
        ['-ac', '--ignore-existing', '-P', 'src/', 'dst/'],
    ],
)
def test_partial_refused(args: list[str]) -> None:
    result = run(*args)
    assert result.returncode == 1
    assert '--partial-dir' in result.stderr


def test_checksum_required() -> None:
    result = run('-avP', 'src/', 'dst/')
    assert result.returncode == 1
    assert '--checksum' in result.stderr


@pytest.mark.skipif(not RSYNC.exists(), reason='needs /usr/bin/rsync')
@pytest.mark.parametrize(
    'flags',
    [
        ['-acv', '--partial-dir=.rsync-partial', '--info=progress2'],
        ['-av', '-P', '--allow-unsafe-copy'],
    ],
)
def test_allowed_runs_rsync(tmp_path: Path, flags: list[str]) -> None:
    src = tmp_path / 'src'
    src.mkdir()
    (src / 'file').write_text('data')
    result = run(*flags, '--ignore-existing', f'{src}/', f'{tmp_path / "dst"}/')
    assert result.returncode == 0, result.stderr
    assert (tmp_path / 'dst/file').read_text() == 'data'
