import json
import shlex
import subprocess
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
    config = tomllib.loads(path.read_text())
    assert config == tomllib.loads(DEFAULTS.read_text())
    assert config['features']['memories'] is True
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
    config = tomllib.loads(text)
    assert config['otel'] == OTEL
    assert config['features']['memories'] is True


def test_seed_memories_once(tmp_path: Path) -> None:
    path = tmp_path / 'config.toml'
    local = """[features]
shell_tool = false  # local choice

[memories]
use_memories = false
disable_on_external_context = true
"""
    path.write_text(local)
    codex_defaults.apply_defaults(DEFAULTS, path)
    text = path.read_text()
    assert '# local choice' in text
    config = tomllib.loads(text)
    assert config['features'] == {'shell_tool': False, 'memories': True}
    assert config['memories'] == tomllib.loads(local)['memories']

    # An opt-out after the first run must survive the next upgrade.
    path.write_text(text.replace('memories = true', 'memories = false'))
    before = path.stat()
    codex_defaults.apply_defaults(DEFAULTS, path)
    assert path.stat().st_ino == before.st_ino
    assert tomllib.loads(path.read_text())['features']['memories'] is False


@pytest.mark.parametrize(
    'setting',
    ['features.memories', 'features.memory_tool', 'memories.generate_memories'],
)
def test_keep_memory_opt_out(tmp_path: Path, setting: str) -> None:
    path = tmp_path / 'config.toml'
    local = f'{setting} = false\n'
    path.write_text(local)
    codex_defaults.apply_defaults(DEFAULTS, path)
    assert tomllib.loads(path.read_text()) == {
        'approvals_reviewer': 'auto_review',
        'otel': OTEL,
        **tomllib.loads(local),
    }


@pytest.mark.parametrize('setting', ['features.other = true', 'features.memories = 1'])
def test_reject_unmanaged_feature_defaults(tmp_path: Path, setting: str) -> None:
    defaults = tmp_path / 'defaults.toml'
    defaults.write_text(setting)
    path = tmp_path / 'config.toml'
    with pytest.raises(ValueError, match=r'features\.memories'):
        codex_defaults.apply_defaults(defaults, path)
    assert not path.exists()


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
    'content',
    [
        '[bad',
        '[approvals_reviewer]\nkey = 1\n',
        'otel = "none"\n',
        'features = false\n',
    ],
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


def test_keep_existing_hook_indices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv('WLR_ENV_PATH', str(ROOT))
    monkeypatch.setenv('CODEX_HOME', str(tmp_path))
    path = tmp_path / 'hooks.json'
    local = {
        'hooks': [{'type': 'mcp_tool', 'server': 'subspace', 'tool': 'codex_claim'}]
    }
    path.write_text(json.dumps({'hooks': {'UserPromptSubmit': [local]}}))
    codex_defaults.main()
    first = path.stat()
    codex_defaults.main()
    assert path.stat().st_ino == first.st_ino
    hooks = json.loads(path.read_text())['hooks']
    assert hooks['UserPromptSubmit'] == [local, *hooks['SessionStart']]
    assert len(hooks['SessionStart']) == 1
    assert hooks['SessionStart'] == hooks['SubagentStart'] == hooks['PostToolUse']


@pytest.mark.parametrize('content', ['{', '[]', '{"hooks":{"PostToolUse":{}}}'])
def test_preserve_invalid_hooks(tmp_path: Path, content: str) -> None:
    path = tmp_path / 'hooks.json'
    path.write_text(content)
    with pytest.raises(ValueError):
        codex_defaults.install_model_hooks(ROOT / 'lib/codex-model.py', path)
    assert path.read_text() == content


def test_model_hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('WLR_ENV_PATH', str(ROOT))
    monkeypatch.setenv('CODEX_HOME', str(tmp_path))
    codex_defaults.main()
    hooks = json.loads((tmp_path / 'hooks.json').read_text())['hooks']
    catalog = tmp_path / 'models_cache.json'
    catalog.write_text(
        json.dumps({'models': [{'slug': 'a', 'display_name': 'Model A'}]})
    )

    def report(
        event: str, model: str, session: str = 'root', agent: str | None = None
    ) -> str:
        command = hooks[event][0]['hooks'][0]['command']
        payload = {
            'hook_event_name': event,
            'session_id': session,
            'model': model,
            'agent_id': agent,
        }
        output = subprocess.check_output(  # noqa: S603
            shlex.split(command), input=json.dumps(payload), text=True
        )
        if not output:
            return ''
        result = json.loads(output)['hookSpecificOutput']
        assert result['hookEventName'] == event
        return result['additionalContext']

    first = report('SessionStart', 'a')
    assert 'Model A' in first and 'model ID: a' in first
    assert not report('UserPromptSubmit', 'a')
    assert report('UserPromptSubmit', 'a', session='other') == first
    assert 'model ID: b' in report('SubagentStart', 'b', agent='child')
    assert not report('PostToolUse', 'b', agent='child')
    assert not report('PostToolUse', 'a')
    assert 'model ID: b' in report('UserPromptSubmit', 'b')
    assert not report('PostToolUse', 'b')
    assert report('PostToolUse', 'a') == first
    assert report('SessionStart', 'a') == first
    catalog.write_text('{')
    assert 'model ID: b' in report('UserPromptSubmit', 'b')
    catalog.unlink()
    assert 'model ID: a' in report('UserPromptSubmit', 'a')
