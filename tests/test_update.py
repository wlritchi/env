import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'bin/meta/wlr-update'
PUBLIC_URL = 'https://github.com/wlritchi/env'


def run(command: list[str], env: dict[str, str]) -> str:
    result = subprocess.run(  # noqa: S603
        command, env=env, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def base_env(tmp_path: Path) -> tuple[dict[str, str], Path, Path]:
    """Returns an environment with a fake network, its HOME, and its git config."""
    home = tmp_path / 'home'
    home.mkdir()
    startup = tmp_path / 'startup.bash'
    startup.write_text('curl() { return 0; }\n')
    config = home / '.gitconfig'
    config.write_text(
        '[user]\n\tname = Test User\n\temail = test@example.com\n'
        '[gpg]\n\tformat = ssh\n[commit]\n\tgpgsign = false\n'
    )
    env = {
        'HOME': str(home),
        'PATH': f'{ROOT / "bin/early"}:/usr/bin:/bin',
        'GIT_CONFIG_NOSYSTEM': '1',
        'GIT_CONFIG_GLOBAL': str(config),
        'GIT_TERMINAL_PROMPT': '0',
        'BASH_ENV': str(startup),
        'LC_ALL': 'C',
        'TERM': 'xterm',
        # Keep wlr-update away from the tmux server of the user.
        'TMUX_TMPDIR': str(tmp_path / 'tmux'),
    }
    return env, home, config


def signed_commit(
    env: dict[str, str],
    repo: Path,
    key: Path,
    path: str,
    content: str,
    mode: int = 0o644,
) -> str:
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(content)
    file.chmod(mode)
    run(['git', '-C', str(repo), 'add', path], env)
    run(
        [
            'git',
            '-C',
            str(repo),
            '-c',
            'gpg.ssh.program=ssh-keygen',
            '-c',
            f'user.signingkey={key}',
            'commit',
            '-S',
            '-m',
            f'Change {path}',
        ],
        env,
    )
    return run(['git', '-C', str(repo), 'rev-parse', 'HEAD'], env)


class Checkout:
    """A public checkout that tracks a local remote with a trusted signing key."""

    def __init__(self, tmp_path: Path) -> None:
        self.env, self.home, self.config = base_env(tmp_path)
        self.key = tmp_path / 'trusted'
        run(
            ['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(self.key)],
            self.env,
        )
        self.remote = tmp_path / 'remote'
        run(['git', 'init', '-b', 'main', str(self.remote)], self.env)
        signed_commit(
            self.env,
            self.remote,
            self.key,
            '.allowed_signers',
            f'test@example.com {self.key.with_suffix(".pub").read_text()}',
        )
        self.public = self.home / 'public'
        self.env['WLR_ENV_PATH'] = str(self.public)
        run(['git', 'clone', str(self.remote), str(self.public)], self.env)
        run(
            ['git', '-C', str(self.public), 'remote', 'set-url', 'origin', PUBLIC_URL],
            self.env,
        )
        run(
            ['git', 'config', '--global', f'url.{self.remote}.insteadOf', PUBLIC_URL],
            self.env,
        )
        self.state = self.home / '.local/state/wlrenv/update'

    def head(self) -> str:
        return run(['git', '-C', str(self.public), 'rev-parse', 'HEAD'], self.env)

    def upstream(self, path: str, content: str, mode: int = 0o644) -> str:
        return signed_commit(self.env, self.remote, self.key, path, content, mode)

    def update(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603
            ['bash', str(SCRIPT), *args],  # noqa: S607
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def pending(self) -> list[str]:
        file = self.state / 'pending'
        return file.read_text().splitlines() if file.exists() else []

    def log(self) -> str:
        return (self.state / 'auto.log').read_text()

    def local_commit(self) -> None:
        """Adds a local commit, as wlr-reconcile-dotfiles would leave behind."""
        (self.public / 'local').write_text('Local change\n')
        run(['git', '-C', str(self.public), 'add', 'local'], self.env)
        run(['git', '-C', str(self.public), 'commit', '-m', 'Local'], self.env)


# A post-upgrade hook that records each run, and defers a step in auto mode
# while $HOME/defer exists, or fails while $HOME/fail exists.
HOOK = '''#!/bin/sh
printf '%s %s\\n' "${WLR_UPDATE_AUTO:-fg}" "$WLR_UPGRADE_OLD_COMMIT" >>"$HOME/hook-runs"
[ -e "$HOME/fail" ] && exit 1
if [ -n "$WLR_UPDATE_AUTO" ] && [ -e "$HOME/defer" ]; then
    echo 'Needs sudo.' >>"$WLR_UPDATE_DEFER_FILE"
fi
exit 0
'''


def hook_runs(checkout: Checkout) -> list[str]:
    file = checkout.home / 'hook-runs'
    return file.read_text().splitlines() if file.exists() else []


@pytest.mark.parametrize('private', [False, True])
@pytest.mark.parametrize('signature', ['trusted', 'untrusted', 'unsigned'])
def test_early_update_verifies_without_signing_wrapper(
    tmp_path: Path, private: bool, signature: str
) -> None:
    env, home, config = base_env(tmp_path)
    config.write_text(
        config.read_text() + '[gpg "ssh"]\n\tprogram = wlr-git-ssh-sign\n'
    )
    trusted_key = tmp_path / 'trusted'
    untrusted_key = tmp_path / 'untrusted'
    for key in (trusted_key, untrusted_key):
        run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], env)
    public = home / 'public checkout'
    env['WLR_ENV_PATH'] = str(public)
    checkouts = [public]
    if private:
        checkouts.append(home / '.wlrenv-private')
    target = checkouts[-1]
    original_commit = ''
    incoming_commit = ''
    for index, checkout in enumerate(checkouts):
        remote = tmp_path / f'remote-{index}'
        run(['git', 'init', '-b', 'main', str(remote)], env)
        (remote / '.allowed_signers').write_text(
            f'test@example.com {trusted_key.with_suffix(".pub").read_text()}'
        )
        run(['git', '-C', str(remote), 'add', '.allowed_signers'], env)
        run(['git', '-C', str(remote), 'commit', '-m', 'Initial signers'], env)
        run(['git', 'clone', str(remote), str(checkout)], env)
        if checkout == public:
            run(
                ['git', '-C', str(checkout), 'remote', 'set-url', 'origin', PUBLIC_URL],
                env,
            )
            run(
                ['git', 'config', '--global', f'url.{remote}.insteadOf', PUBLIC_URL],
                env,
            )
        if checkout != target:
            continue
        original_commit = run(['git', '-C', str(checkout), 'rev-parse', 'HEAD'], env)
        (remote / 'update').write_text('New content\n')
        run(['git', '-C', str(remote), 'add', 'update'], env)
        signing_args: list[str] = []
        if signature != 'unsigned':
            key = trusted_key if signature == 'trusted' else untrusted_key
            signing_args = [
                '-c',
                'gpg.ssh.program=ssh-keygen',
                '-c',
                f'user.signingkey={key}',
            ]
        run(
            [
                'git',
                '-C',
                str(remote),
                *signing_args,
                'commit',
                *(['-S'] if signing_args else []),
                '-m',
                'Update',
            ],
            env,
        )
        incoming_commit = run(['git', '-C', str(remote), 'rev-parse', 'HEAD'], env)

    assert run(['bash', '-c', 'command -v wlr-git-ssh-sign || true'], env) == ''
    assert run(['bash', '-c', 'command -v uv || true'], env) == ''
    original_config = config.read_text()
    result = subprocess.run(  # noqa: S603
        ['bash', str(SCRIPT)],  # noqa: S607
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    expected_commit = incoming_commit if signature == 'trusted' else original_commit
    assert run(['git', '-C', str(target), 'rev-parse', 'HEAD'], env) == expected_commit
    # Agents start worktrees from origin/main, so no remote-tracking branch
    # can move to a commit without a trusted signature. (The insteadOf rule
    # makes wlr-update fetch the public repo with a remote named updates.)
    tracking = run(
        [
            'git',
            '-C',
            str(target),
            'for-each-ref',
            '--format=%(objectname)',
            'refs/remotes/*/main',
        ],
        env,
    ).split()
    assert (incoming_commit in tracking) == (signature == 'trusted')
    assert result.returncode == (0 if signature == 'trusted' else 1), result.stderr
    if signature != 'trusted':
        assert 'bad signature' in result.stderr + result.stdout
        assert not (target / 'update').exists()
    assert config.read_text() == original_config


@pytest.mark.parametrize('upstream_moved', [True, False])
def test_local_commits_are_rebased_onto_upstream(
    tmp_path: Path, upstream_moved: bool
) -> None:
    checkout = Checkout(tmp_path)
    env = checkout.env
    # A stand-in for the signing wrapper, so the rebase can sign without a
    # confirmation prompt. Only the update script puts it on PATH.
    checkout.upstream(
        'bin/git/wlr-git-ssh-sign', '#!/bin/sh\nexec ssh-keygen "$@"\n', 0o755
    )
    run(['git', '-C', str(checkout.public), 'pull', '-q'], env)
    checkout.local_commit()
    checkout.config.write_text(
        checkout.config.read_text()
        + f'[user]\n\tsigningkey = {checkout.key}\n'
        + '[gpg "ssh"]\n\tprogram = wlr-git-ssh-sign\n'
        + '[commit]\n\tgpgsign = true\n'
    )
    assert run(['bash', '-c', 'command -v wlr-git-ssh-sign || true'], env) == ''
    if upstream_moved:
        checkout.upstream('update', 'New content\n')

    result = checkout.update()
    output = result.stdout + result.stderr
    public = checkout.public
    subjects = run(['git', '-C', str(public), 'log', '--format=%s'], env).splitlines()
    assert (public / 'local').exists()
    assert result.returncode == 0, output
    if upstream_moved:
        assert 'rebasing' in output
        assert subjects[:2] == ['Local', 'Change update']
        assert (public / 'update').exists()
        assert run(['git', '-C', str(public), 'rev-parse', 'HEAD~1'], env) == run(
            ['git', '-C', str(checkout.remote), 'rev-parse', 'HEAD'], env
        )
        run(
            [
                'git',
                '-C',
                str(public),
                '-c',
                'gpg.ssh.program=ssh-keygen',
                '-c',
                f'gpg.ssh.allowedSignersFile={public / ".allowed_signers"}',
                'verify-commit',
                'HEAD',
            ],
            env,
        )
    else:
        assert 'ahead of upstream' in output
        assert subjects[0] == 'Local'
    assert run(['git', '-C', str(public), 'status', '--porcelain', '-uno'], env) == ''
    assert checkout.pending() == []


def test_auto_fast_forwards_and_runs_post_upgrade(tmp_path: Path) -> None:
    checkout = Checkout(tmp_path)
    original = checkout.head()
    incoming = checkout.upstream('hooks/post-upgrade', HOOK, 0o755)

    result = checkout.update('--auto')

    assert result.returncode == 0, checkout.log()
    assert result.stdout + result.stderr == ''
    assert checkout.head() == incoming
    assert hook_runs(checkout) == [f'1 {original}']
    assert (checkout.state / 'applied').read_text().split() == [incoming, '-']
    assert checkout.pending() == []

    # Nothing new: the hook does not run again.
    assert checkout.update('--auto').returncode == 0
    assert hook_runs(checkout) == [f'1 {original}']


def test_first_run_does_not_run_post_upgrade(tmp_path: Path) -> None:
    checkout = Checkout(tmp_path)
    checkout.upstream('hooks/post-upgrade', HOOK, 0o755)
    run(['git', '-C', str(checkout.public), 'pull', '-q'], checkout.env)

    assert checkout.update('--auto').returncode == 0, checkout.log()
    assert hook_runs(checkout) == []
    assert (checkout.state / 'applied').read_text().split() == [checkout.head(), '-']


def test_auto_leaves_the_rebase_to_the_user(tmp_path: Path) -> None:
    checkout = Checkout(tmp_path)
    checkout.local_commit()
    local = checkout.head()
    checkout.upstream('update', 'New content\n')

    result = checkout.update('--auto')

    assert result.returncode == 0, checkout.log()
    assert checkout.head() == local
    assert checkout.pending() == [
        'public: local commits need a rebase onto upstream, which signs them.'
    ]
    status = checkout.update('--status')
    assert status.returncode == 1
    assert 'rebase' in status.stdout


def test_auto_stops_before_the_fetch_on_drift(tmp_path: Path) -> None:
    checkout = Checkout(tmp_path)
    original = checkout.head()
    checkout.upstream('update', 'New content\n')
    reconcile = checkout.home / '.local/bin/wlr-reconcile-dotfiles'
    reconcile.parent.mkdir(parents=True)
    reconcile.write_text('#!/bin/sh\n[ "$1" = --check ] && exit 1\nexit 0\n')
    reconcile.chmod(0o755)

    result = checkout.update('--auto')

    assert result.returncode == 0, checkout.log()
    assert checkout.head() == original
    assert len(checkout.pending()) == 1
    assert 'drifted' in checkout.pending()[0]


def test_deferred_steps_wait_for_the_user(tmp_path: Path) -> None:
    checkout = Checkout(tmp_path)
    original = checkout.head()
    (checkout.home / 'defer').touch()
    incoming = checkout.upstream('hooks/post-upgrade', HOOK, 0o755)

    assert checkout.update('--auto').returncode == 0, checkout.log()
    assert checkout.head() == incoming
    assert checkout.pending() == ['Needs sudo.']
    assert (checkout.state / 'applied').read_text().split() == [original, '-']

    # Later auto runs do not run the hooks again for the same commits.
    assert checkout.update('--auto').returncode == 0, checkout.log()
    assert hook_runs(checkout) == [f'1 {original}']
    assert checkout.pending() == ['Needs sudo.']

    # A foreground run does the deferred steps.
    result = checkout.update()
    assert result.returncode == 0, result.stdout + result.stderr
    assert hook_runs(checkout) == [f'1 {original}', f'fg {original}']
    assert (checkout.state / 'applied').read_text().split() == [incoming, '-']
    assert not (checkout.state / 'deferred').exists()
    assert checkout.pending() == []
    assert checkout.update('--status').returncode == 0


def test_failed_post_upgrade_runs_again(tmp_path: Path) -> None:
    checkout = Checkout(tmp_path)
    (checkout.home / 'fail').touch()
    checkout.upstream('hooks/post-upgrade', HOOK, 0o755)

    assert checkout.update('--auto').returncode == 1
    assert len(checkout.pending()) == 1
    assert checkout.pending()[0].startswith('failed: post-upgrade hook')

    (checkout.home / 'fail').unlink()
    assert checkout.update('--auto').returncode == 0, checkout.log()
    assert len(hook_runs(checkout)) == 2
    assert checkout.pending() == []


def test_auto_skips_while_another_update_runs(tmp_path: Path) -> None:
    checkout = Checkout(tmp_path)
    original = checkout.head()
    checkout.upstream('update', 'New content\n')
    lock = checkout.state / 'lock'
    lock.mkdir(parents=True)
    (lock / 'pid').write_text(f'{run(["sh", "-c", "echo $PPID"], checkout.env)}\n')

    assert checkout.update('--auto').returncode == 0
    assert checkout.head() == original
    assert 'another update runs' in checkout.log()

    # A lock of a process that has ended is stale.
    (lock / 'pid').write_text('999999999\n')
    assert checkout.update('--auto').returncode == 0, checkout.log()
    assert checkout.head() != original


def test_missing_checkout_is_a_failure(tmp_path: Path) -> None:
    checkout = Checkout(tmp_path)
    checkout.env['WLR_ENV_PATH'] = str(tmp_path / 'removed worktree')

    assert checkout.update('--auto').returncode == 1
    assert checkout.pending() == [
        f'failed: cannot read the commit of {tmp_path / "removed worktree"}'
    ]
    assert not (checkout.state / 'applied').exists()
