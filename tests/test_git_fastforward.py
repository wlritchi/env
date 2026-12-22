import fcntl
import subprocess
from pathlib import Path

import pytest

from wlrenv import git_fastforward


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(  # noqa: S603
        ['git', '-C', str(cwd), *args],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def rev(cwd: Path, ref: str) -> str:
    return git(cwd, 'rev-parse', ref)


class World:
    """An upstream repository and a clone of it in a temporary HOME."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.home = tmp_path / 'home'
        self.home.mkdir()
        config = tmp_path / 'gitconfig'
        config.write_text(
            '[user]\n\tname = Test User\n\temail = test@example.com\n'
            '[commit]\n\tgpgsign = false\n[init]\n\tdefaultBranch = main\n'
        )
        monkeypatch.setenv('HOME', str(self.home))
        monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(config))
        monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
        monkeypatch.delenv('WLR_ENV_PATH', raising=False)
        monkeypatch.delenv('PRIVATE_ENV_PATH', raising=False)
        self.upstream = tmp_path / 'upstream'
        git(tmp_path, 'init', '-q', str(self.upstream))
        self.commit(self.upstream, 'first')
        self.commit(self.upstream, 'second')
        self.repo = self.clone('repo')

    def clone(self, name: str) -> Path:
        path = self.home / name
        git(self.home, 'clone', '-q', str(self.upstream), str(path))
        return path

    def commit(self, repo: Path, name: str) -> str:
        (repo / name).write_text(f'{name}\n')
        git(repo, 'add', name)
        git(repo, 'commit', '-q', '-m', name)
        return rev(repo, 'HEAD')

    def advance(self) -> str:
        return self.commit(self.upstream, 'third')

    def run(self, *args: str) -> int:
        return git_fastforward.main(list(args))


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return World(tmp_path, monkeypatch)


def test_moves_remote_branch_and_clean_checkout(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    new = world.advance()
    assert world.run(str(world.repo)) == 0
    assert rev(world.repo, 'origin/main') == new
    assert rev(world.repo, 'main') == new
    assert (world.repo / 'third').exists()
    assert 'origin/main' in capsys.readouterr().out


def test_moves_branch_that_is_not_checked_out(world: World) -> None:
    git(world.repo, 'branch', '--track', 'other', 'origin/main')
    git(world.repo, 'branch', 'untracked')
    old = rev(world.repo, 'main')
    new = world.advance()
    world.run(str(world.repo))
    assert rev(world.repo, 'other') == new
    assert rev(world.repo, 'untracked') == old


def test_keeps_remote_branch_after_force_push(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    old = rev(world.repo, 'origin/main')
    git(world.upstream, 'reset', '-q', '--hard', 'HEAD~1')
    world.advance()
    world.run(str(world.repo))
    assert rev(world.repo, 'origin/main') == old
    assert rev(world.repo, 'main') == old
    assert 'not a fast-forward' in capsys.readouterr().err


def test_keeps_checkout_with_tracked_changes(world: World) -> None:
    old = rev(world.repo, 'main')
    (world.repo / 'first').write_text('edited\n')
    new = world.advance()
    world.run(str(world.repo))
    assert rev(world.repo, 'origin/main') == new
    assert rev(world.repo, 'main') == old
    assert (world.repo / 'first').read_text() == 'edited\n'


def test_keeps_checkout_with_staged_changes(world: World) -> None:
    old = rev(world.repo, 'main')
    (world.repo / 'staged').write_text('staged\n')
    git(world.repo, 'add', 'staged')
    world.advance()
    world.run(str(world.repo))
    assert rev(world.repo, 'main') == old


def test_moves_checkout_with_untracked_files(world: World) -> None:
    (world.repo / 'scratch').write_text('scratch\n')
    new = world.advance()
    world.run(str(world.repo))
    assert rev(world.repo, 'main') == new
    assert (world.repo / 'scratch').exists()


def test_keeps_diverged_branch(world: World) -> None:
    local = world.commit(world.repo, 'local')
    new = world.advance()
    world.run(str(world.repo))
    assert rev(world.repo, 'origin/main') == new
    assert rev(world.repo, 'main') == local


def test_moves_clean_linked_worktree(world: World) -> None:
    worktree = world.home / 'worktree'
    git(
        world.repo,
        'worktree',
        'add',
        '-q',
        '--track',
        '-b',
        'feature',
        str(worktree),
        'origin/main',
    )
    new = world.advance()
    world.run(str(world.repo))
    assert rev(world.repo, 'feature') == new
    assert (worktree / 'third').exists()


def test_keeps_branch_in_stopped_rebase(world: World) -> None:
    worktree = world.home / 'worktree'
    git(
        world.repo,
        'worktree',
        'add',
        '-q',
        '--track',
        '-b',
        'feature',
        str(worktree),
        'origin/main',
    )
    old = rev(worktree, 'HEAD')
    # The rebase stops after the first commit, with a detached HEAD.
    subprocess.run(  # noqa: S603
        ['git', '-C', str(worktree), 'rebase', '-q', '--exec', 'false', 'HEAD~1'],  # noqa: S607
        capture_output=True,
        check=False,
    )
    assert (worktree / '.git').is_file()
    rebase_dir = Path(git(worktree, 'rev-parse', '--path-format=absolute', '--git-dir'))
    assert (rebase_dir / 'rebase-merge').is_dir()
    world.advance()
    world.run(str(world.repo))
    assert rev(world.repo, 'feature') == old


def test_keeps_worktree_in_bisect(world: World) -> None:
    old = rev(world.repo, 'main')
    git(world.repo, 'bisect', 'start')
    world.advance()
    world.run(str(world.repo))
    assert rev(world.repo, 'main') == old


def test_skips_wlrenv_repositories(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    wlrenv = world.clone('.wlrenv')
    worktree = world.home / 'wlrenv-worktree'
    git(
        wlrenv,
        'worktree',
        'add',
        '-q',
        '--track',
        '-b',
        'feature',
        str(worktree),
        'origin/main',
    )
    private = world.clone('elsewhere')
    monkeypatch.setenv('PRIVATE_ENV_PATH', str(private))
    old = rev(wlrenv, 'origin/main')
    world.advance()
    world.run(str(wlrenv), str(worktree), str(private))
    assert rev(wlrenv, 'origin/main') == old
    assert rev(wlrenv, 'feature') == old
    assert rev(private, 'origin/main') == old


def test_opt_out(world: World) -> None:
    git(world.repo, 'config', 'wlrenv.autoFastForward', 'false')
    old = rev(world.repo, 'origin/main')
    world.advance()
    world.run(str(world.repo))
    assert rev(world.repo, 'origin/main') == old


def test_reads_maintenance_repo(world: World) -> None:
    git(world.home, 'config', '--global', '--add', 'maintenance.repo', str(world.repo))
    git(
        world.home,
        'config',
        '--global',
        '--add',
        'maintenance.repo',
        str(world.home / 'gone'),
    )
    new = world.advance()
    assert world.run() == 0
    assert rev(world.repo, 'main') == new


def test_dry_run_changes_nothing(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    old = rev(world.repo, 'main')
    world.advance()
    world.run('--dry-run', str(world.repo))
    assert rev(world.repo, 'origin/main') == old
    assert rev(world.repo, 'main') == old
    assert 'origin/main' in capsys.readouterr().out


def test_second_run_stops_while_locked(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    old = rev(world.repo, 'main')
    world.advance()
    lock_dir = world.home / '.local/state/wlrenv'
    lock_dir.mkdir(parents=True)
    with (lock_dir / 'git-fastforward.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert world.run(str(world.repo)) == 0
    assert rev(world.repo, 'main') == old
    assert 'another run' in capsys.readouterr().out


def test_git_env_cannot_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('SSH_AUTH_SOCK', '/run/agent')
    monkeypatch.setenv('SSH_ASKPASS', '/bin/askpass')
    env = git_fastforward.git_env()
    assert 'SSH_AUTH_SOCK' not in env
    assert 'SSH_ASKPASS' not in env
    assert env['GIT_TERMINAL_PROMPT'] == '0'
    assert 'BatchMode=yes' in env['GIT_SSH_COMMAND']
    assert 'PubkeyAuthentication=no' in env['GIT_SSH_COMMAND']


def test_fast_forward_refspecs() -> None:
    assert git_fastforward.fast_forward_refspecs(
        ['+refs/heads/*:refs/remotes/origin/*', '^refs/heads/tmp/*']
    ) == ['refs/heads/*:refs/remotes/origin/*', '^refs/heads/tmp/*']
    assert git_fastforward.fast_forward_refspecs(['+refs/*:refs/*']) == []
    assert git_fastforward.fast_forward_refspecs(['refs/heads/main']) == []
    assert git_fastforward.fast_forward_refspecs(['^refs/heads/tmp/*']) == []


def test_hooks_do_not_run(world: World) -> None:
    hooks = world.repo / 'tracked-hooks'
    hooks.mkdir()
    marker = world.home / 'hook-ran'
    for name in ('post-merge', 'reference-transaction'):
        hook = hooks / name
        hook.write_text(f'#!/bin/sh\ntouch {marker}\n')
        hook.chmod(0o755)
    git(world.repo, 'config', 'core.hooksPath', str(hooks))
    new = world.advance()
    world.run(str(world.repo))
    assert rev(world.repo, 'main') == new
    assert not marker.exists()


def test_stops_if_wlrenv_is_not_readable(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    (world.home / '.wlrenv').mkdir()
    old = rev(world.repo, 'origin/main')
    world.advance()
    assert world.run(str(world.repo)) == 1
    assert rev(world.repo, 'origin/main') == old
    assert '.wlrenv' in capsys.readouterr().err
