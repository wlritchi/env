import json
from pathlib import Path
from stat import S_IMODE

import pytest

from wlrenv import agy_defaults, config_file

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / 'config/agy/settings.json'
SUBSPACE = 'mcp(subspace_subspace/*)'


def settings_path(home: Path) -> Path:
    return home / '.gemini/antigravity-cli/settings.json'


def test_create_private_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('WLR_ENV_PATH', str(ROOT))
    agy_defaults.main()
    path = settings_path(tmp_path)
    assert json.loads(path.read_text()) == {'permissions': {'allow': [SUBSPACE]}}
    assert S_IMODE(path.stat().st_mode) == 0o600


def test_keep_local_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('WLR_ENV_PATH', str(ROOT))
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    local = {
        'allowNonWorkspaceAccess': True,
        'colorScheme': 'dark',
        'permissions': {
            'allow': ['mcp(subspace_subspace/catch_up)', 'command(hyperspace)'],
            'deny': ['command(rm)'],
        },
        'trustedWorkspaces': ['/my/repo'],
    }
    path.write_text(json.dumps(local, indent=2) + '\n')
    agy_defaults.main()
    local['permissions']['allow'].append(SUBSPACE)  # type: ignore[index, union-attr]
    assert path.read_text() == json.dumps(local, indent=2) + '\n'


def test_skip_unchanged_file(tmp_path: Path) -> None:
    path = tmp_path / 'settings.json'
    original = (
        '{"permissions": {"allow": ["command(true)", "mcp(subspace_subspace/*)"]}}'
    )
    path.write_text(original)
    first = path.stat()
    agy_defaults.apply_defaults(DEFAULTS, path)
    assert path.read_text() == original
    assert path.stat().st_ino == first.st_ino
    assert path.stat().st_mtime_ns == first.st_mtime_ns


def test_merge_values() -> None:
    current: dict[str, agy_defaults.Json] = {'a': 1, 'b': {'c': [1, 2]}, 'f': 'same'}
    defaults: dict[str, agy_defaults.Json] = {
        'a': True,
        'b': {'c': [2, 3], 'd': {}},
        'e': 'x',
        'f': 'same',
    }
    assert agy_defaults.merge(current, defaults)
    assert current == {'a': True, 'b': {'c': [1, 2, 3], 'd': {}}, 'e': 'x', 'f': 'same'}
    assert not agy_defaults.merge(current, defaults)


@pytest.mark.parametrize(
    'content',
    [
        '{"permissions": ',
        '[]',
        '{"permissions": []}',
        '{"permissions": {"allow": "mcp(subspace_subspace/*)"}}',
    ],
)
def test_refuse_invalid_settings(tmp_path: Path, content: str) -> None:
    path = tmp_path / 'settings.json'
    path.write_text(content)
    with pytest.raises(ValueError):
        agy_defaults.apply_defaults(DEFAULTS, path)
    assert path.read_text() == content


def test_refuse_object_for_single_value() -> None:
    with pytest.raises(ValueError, match=r'a\.b: expected a single value'):
        agy_defaults.merge({'a': {'b': [1]}}, {'a': {'b': 1}})


def test_follow_symlink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('WLR_ENV_PATH', str(ROOT))
    target = tmp_path / 'store.json'
    target.write_text('{}')
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.symlink_to(target)
    agy_defaults.main()
    assert path.is_symlink()
    assert json.loads(target.read_text()) == {'permissions': {'allow': [SUBSPACE]}}


def test_concurrent_edit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / 'settings.json'
    saved = '{"trustedWorkspaces": ["/new"]}'
    read = config_file.read_config

    def read_then_save(path: Path) -> bytes | None:
        original = read(path)
        path.write_text(saved)
        return original

    monkeypatch.setattr(agy_defaults, 'read_config', read_then_save)
    with pytest.raises(RuntimeError, match='retry wlr-agy-defaults'):
        agy_defaults.apply_defaults(DEFAULTS, path)
    assert path.read_text() == saved
    assert list(tmp_path.iterdir()) == [path]
