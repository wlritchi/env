import tomllib
from pathlib import Path
from stat import S_IMODE

import pytest

from wlrenv import codex_defaults

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / 'config/codex/defaults.toml'
REVIEWER = 'approvals_reviewer = "auto_review"\n'
OTEL = tomllib.loads(DEFAULTS.read_text())['otel']


def test_create_private_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.delenv('CODEX_HOME', raising=False)
    monkeypatch.setenv('WLR_ENV_PATH', str(ROOT))
    codex_defaults.main()
    path = tmp_path / '.codex/config.toml'
    assert path.read_text().startswith(REVIEWER)
    assert tomllib.loads(path.read_text()) == tomllib.loads(DEFAULTS.read_text())
    assert S_IMODE(path.stat().st_mode) == 0o600
    assert (tmp_path / '.codex/rules/wlrenv.rules').read_bytes() == (
        ROOT / 'config/codex/wlrenv.rules'
    ).read_bytes()


def test_sync_rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('WLR_ENV_PATH', str(ROOT))
    monkeypatch.setenv('CODEX_HOME', str(tmp_path))
    rules = tmp_path / 'rules'
    rules.mkdir()
    local = rules / 'default.rules'
    local.write_text('# local approvals\n')
    managed = rules / 'wlrenv.rules'
    source = ROOT / 'config/codex/wlrenv.rules'
    managed.symlink_to(source)
    codex_defaults.main()
    assert not managed.is_symlink()
    assert managed.read_bytes() == source.read_bytes()
    first = managed.stat()
    codex_defaults.main()
    assert managed.stat().st_ino == first.st_ino
    assert local.read_text() == '# local approvals\n'


def test_insert_before_tables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('WLR_ENV_PATH', str(ROOT))
    monkeypatch.setenv('CODEX_HOME', str(tmp_path))
    path = tmp_path / 'config.toml'
    model = 'model = "local"  # preferred model\n'
    tables = """
[plugins."example@local"]
enabled = true

[hooks.state."example:session_start"]
hash = "local hash"

[projects."/my/repo"]
trust_level = "trusted"
"""
    path.write_text(model + tables)
    codex_defaults.main()
    text = path.read_text()
    assert text.startswith(model + REVIEWER + tables)
    assert tomllib.loads(text)['otel'] == OTEL


def test_sync_and_skip_unchanged_file(tmp_path: Path) -> None:
    path = tmp_path / 'config.toml'
    original = 'approvals_reviewer = "user"  # local comment\n[tui]\nfoo = true\n'
    path.write_text(original)
    codex_defaults.apply_defaults(DEFAULTS, path)
    text = path.read_text()
    assert text.startswith(original.replace('"user"', '"auto_review"'))
    assert tomllib.loads(text)['otel'] == OTEL
    first = path.stat()
    codex_defaults.apply_defaults(DEFAULTS, path)
    assert path.stat().st_ino == first.st_ino
    assert path.stat().st_mtime_ns == first.st_mtime_ns


def test_replace_owned_table(tmp_path: Path) -> None:
    path = tmp_path / 'config.toml'
    projects = '[projects."/my/repo"]\ntrust_level = "trusted"\n'
    path.write_text(
        '[otel]\nenvironment = "local"\nmetrics_exporter = "statsig"\n\n' + projects
    )
    codex_defaults.apply_defaults(DEFAULTS, path)
    config = tomllib.loads(path.read_text())
    assert config['otel'] == OTEL
    assert config['projects'] == {'/my/repo': {'trust_level': 'trusted'}}


@pytest.mark.parametrize(
    'content', ['[bad', '[approvals_reviewer]\nkey = 1\n', 'otel = "none"\n']
)
def test_refuse_invalid_config(tmp_path: Path, content: str) -> None:
    path = tmp_path / 'config.toml'
    path.write_text(content)
    with pytest.raises(ValueError):
        codex_defaults.apply_defaults(DEFAULTS, path)
    assert path.read_text() == content


def test_concurrent_edit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / 'config.toml'
    saved = '[projects."/new"]\ntrust_level = "trusted"\n'
    read = codex_defaults.read_config

    def read_then_save(path: Path) -> bytes | None:
        original = read(path)
        path.write_text(saved)
        return original

    monkeypatch.setattr(codex_defaults, 'read_config', read_then_save)
    with pytest.raises(RuntimeError, match='changed during update'):
        codex_defaults.apply_defaults(DEFAULTS, path)
    assert path.read_text() == saved
    assert list(tmp_path.iterdir()) == [path]
