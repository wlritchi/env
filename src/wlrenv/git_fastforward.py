"""Fast-forward the refs and clean worktrees of repositories that git maintenance knows.

See docs/specs/2026-12-21-git-fastforward-design.md.
"""

import argparse
import fcntl
import os
import subprocess
import sys
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

FETCH_TIMEOUT = 600
LOCAL_TIMEOUT = 120
# The post-merge hook of a repository can install tools.
MERGE_TIMEOUT = 600

OPT_OUT_KEY = 'wlrenv.autoFastForward'

# The SSH keys of the user need a YubiKey touch or a confirmation dialog, which
# a background job must not cause. So SSH remotes fail without a prompt.
SSH_COMMAND = (
    'ssh -o BatchMode=yes -o IdentityAgent=none -o PubkeyAuthentication=no'
    ' -o ConnectTimeout=30'
)

# Files and directories in a git dir that show an operation in progress.
IN_PROGRESS = (
    'MERGE_HEAD',
    'CHERRY_PICK_HEAD',
    'REVERT_HEAD',
    'BISECT_LOG',
    'rebase-merge',
    'rebase-apply',
    'sequencer',
)

# For checks only: do not start an fsmonitor daemon in each worktree.
NO_FSMONITOR = ('-c', 'core.fsmonitor=false')

# No hook runs: after a fetch, a hook can come from the remote (a tracked
# core.hooksPath, or a pre-commit config), and no user sees the run.
NO_HOOKS = ('-c', 'core.hooksPath=/dev/null')


class GitError(Exception):
    pass


def git_env() -> dict[str, str]:
    env = dict(os.environ)
    for name in ('SSH_AUTH_SOCK', 'SSH_ASKPASS', 'SSH_ASKPASS_REQUIRE'):
        env.pop(name, None)
    env.update(
        GIT_TERMINAL_PROMPT='0',
        # Credential helpers still run; only the prompt after them is empty.
        GIT_ASKPASS='true',
        GIT_SSH_COMMAND=SSH_COMMAND,
        GIT_MERGE_AUTOEDIT='no',
        GIT_HTTP_LOW_SPEED_LIMIT='1000',
        GIT_HTTP_LOW_SPEED_TIME='60',
    )
    return env


def abbreviate(path: Path) -> str:
    home = Path.home()
    if home in path.parents:
        return f'~/{path.relative_to(home)}'
    return str(path)


def short_ref(ref: str) -> str:
    for prefix in ('refs/remotes/', 'refs/heads/', 'refs/tags/'):
        if ref.startswith(prefix):
            return ref.removeprefix(prefix)
    return ref


@dataclass(frozen=True)
class Worktree:
    path: Path
    branch: str | None
    bare: bool


@dataclass(frozen=True)
class Branch:
    ref: str
    oid: str
    upstream: str


class Repo:
    def __init__(
        self, path: Path, env: dict[str, str], dry_run: bool, verbose: bool
    ) -> None:
        self.path = path
        self.env = env
        self.dry_run = dry_run
        self.verbose = verbose
        self.name = abbreviate(path)

    def report(self, message: str) -> None:
        print(f'{self.name}: {message}', flush=True)

    def warn(self, message: str) -> None:
        print(f'{self.name}: {message}', file=sys.stderr, flush=True)

    def note(self, message: str) -> None:
        if self.verbose:
            self.report(message)

    def git(
        self,
        *args: str,
        cwd: Path | None = None,
        check: bool = True,
        timeout: float = LOCAL_TIMEOUT,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(  # noqa: S603
            ['git', '-C', str(cwd or self.path), *NO_HOOKS, *args],  # noqa: S607
            env=env or self.env,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
        if check and result.returncode != 0:
            raise GitError(last_line(result.stderr) or f'git {args[0]} failed')
        return result

    def config(self, *args: str) -> list[str]:
        result = self.git('config', *args, check=False)
        return result.stdout.splitlines() if result.returncode == 0 else []

    def update(self) -> None:
        for remote in self.git('remote').stdout.splitlines():
            self.fetch_remote(remote)
        checked_out = {
            worktree.branch: worktree
            for worktree in self.worktrees()
            if worktree.branch and not worktree.bare
        }
        for branch in self.branches():
            self.update_branch(branch, checked_out.get(branch.ref))

    def fetch_remote(self, remote: str) -> None:
        if self.config('--type=bool', f'remote.{remote}.skipFetchAll') == ['true']:
            self.note(f'{remote}: skipFetchAll is set, skipped')
            return
        refspecs = fast_forward_refspecs(
            self.config('--get-all', f'remote.{remote}.fetch')
        )
        if not refspecs:
            self.note(f'{remote}: no refspec into refs/remotes/, skipped')
            return
        args = [
            'fetch',
            '--porcelain',
            '--no-write-fetch-head',
            '--no-auto-maintenance',
        ]
        if self.dry_run:
            args.append('--dry-run')
        try:
            result = self.git(
                *args, remote, *refspecs, check=False, timeout=FETCH_TIMEOUT
            )
        except subprocess.TimeoutExpired:
            self.warn(f'{remote}: fetch took more than {FETCH_TIMEOUT} s, stopped')
            return
        rejected = False
        for line in result.stdout.splitlines():
            # The flag is one character, and can be a space.
            flag = line[0]
            old, new, ref = line[2:].split(' ', 2)
            name = short_ref(ref)
            if flag == '!':
                rejected = True
            # Tags follow the fetched commits, but only the branches are
            # reported.
            if not ref.startswith('refs/remotes/'):
                continue
            if flag == '!':
                self.warn(
                    f'{name}: not a fast-forward to {new[:12]}, left at {old[:12]}'
                )
            elif flag == '*':
                self.report(f'{name}: new at {new[:12]}')
            elif flag == ' ':
                self.report(f'{name}: {old[:12]}..{new[:12]}')
        if result.returncode != 0 and not rejected:
            self.warn(f'{remote}: fetch failed: {last_line(result.stderr)}')

    def worktrees(self) -> list[Worktree]:
        output = self.git('worktree', 'list', '--porcelain', '-z').stdout
        worktrees: list[Worktree] = []
        for record in output.split('\0\0'):
            fields = [field for field in record.split('\0') if field]
            if not fields:
                continue
            path: Path | None = None
            branch: str | None = None
            bare = False
            for field in fields:
                key, _, value = field.partition(' ')
                if key == 'worktree':
                    path = Path(value)
                elif key == 'branch':
                    branch = value
                elif key == 'bare':
                    bare = True
            if path is not None:
                worktrees.append(Worktree(path, branch, bare))
        return worktrees

    def branches(self) -> list[Branch]:
        output = self.git(
            'for-each-ref',
            '--format=%(refname)%00%(objectname)%00%(upstream)',
            'refs/heads',
        ).stdout
        branches: list[Branch] = []
        for line in output.splitlines():
            ref, oid, upstream = line.split('\0')
            if upstream:
                branches.append(Branch(ref, oid, upstream))
        return branches

    def update_branch(self, branch: Branch, worktree: Worktree | None) -> None:
        name = short_ref(branch.ref)
        result = self.git(
            'rev-parse',
            '--verify',
            '--quiet',
            f'{branch.upstream}^{{commit}}',
            check=False,
        )
        target = result.stdout.strip()
        if result.returncode != 0 or not target:
            self.note(f'{name}: upstream {short_ref(branch.upstream)} is gone, skipped')
            return
        if target == branch.oid:
            return
        ancestor = self.git(
            'merge-base', '--is-ancestor', branch.oid, target, check=False
        )
        if ancestor.returncode != 0:
            self.note(
                f'{name}: not a fast-forward to {short_ref(branch.upstream)}, skipped'
            )
            return
        if worktree is None:
            self.move_branch(branch, target)
        else:
            self.move_worktree(branch, target, worktree.path)

    def move_branch(self, branch: Branch, target: str) -> None:
        name = short_ref(branch.ref)
        if self.dry_run:
            self.report(f'{name}: would move {branch.oid[:12]}..{target[:12]}')
            return
        # Git moves the branch only as a fast-forward from its current value,
        # and refuses if a worktree has it checked out, also in a rebase or a
        # bisect.
        result = self.git(
            'fetch',
            '--no-tags',
            '--no-write-fetch-head',
            '--no-auto-maintenance',
            '.',
            f'{branch.upstream}:{branch.ref}',
            check=False,
        )
        if result.returncode == 0:
            self.report(f'{name}: {branch.oid[:12]}..{target[:12]}')
        elif 'checked out' in result.stderr:
            self.note(f'{name}: in use by a worktree, skipped')
        else:
            self.warn(f'{name}: not moved: {last_line(result.stderr)}')

    def move_worktree(self, branch: Branch, target: str, path: Path) -> None:
        name = short_ref(branch.ref)
        where = abbreviate(path)
        if not path.is_dir():
            self.note(f'{name}: worktree {where} is missing, skipped')
            return
        git_dir = Path(
            self.git(
                'rev-parse', '--path-format=absolute', '--git-dir', cwd=path
            ).stdout.strip()
        )
        busy = [entry for entry in IN_PROGRESS if (git_dir / entry).exists()]
        if busy:
            self.note(f'{name}: {where} has {busy[0]} (operation in progress), skipped')
            return
        status = self.git(
            *NO_FSMONITOR,
            'status',
            '--porcelain=v1',
            '-z',
            '--untracked-files=no',
            '--ignore-submodules=none',
            cwd=path,
            env={**self.env, 'GIT_OPTIONAL_LOCKS': '0'},
        )
        if status.stdout:
            self.note(f'{name}: {where} has changes, skipped')
            return
        # The user or an agent can switch the branch after the worktree list.
        head = self.git('symbolic-ref', '--quiet', 'HEAD', cwd=path, check=False)
        oid = self.git('rev-parse', 'HEAD', cwd=path).stdout.strip()
        if head.stdout.strip() != branch.ref or oid != branch.oid:
            self.note(f'{name}: {where} changed during the run, skipped')
            return
        if self.dry_run:
            self.report(f'{name}: would move {where} {branch.oid[:12]}..{target[:12]}')
            return
        try:
            result = self.git(
                'merge',
                '--ff-only',
                '--no-autostash',
                '--quiet',
                target,
                cwd=path,
                check=False,
                timeout=MERGE_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            self.warn(
                f'{name}: merge in {where} took more than {MERGE_TIMEOUT} s, stopped'
            )
            return
        if result.returncode == 0:
            self.report(f'{name}: {branch.oid[:12]}..{target[:12]} in {where}')
        else:
            self.warn(f'{name}: {where} not moved: {last_line(result.stderr)}')


def last_line(text: str) -> str:
    lines = [line for line in text.splitlines() if line.strip()]
    return lines[-1].strip() if lines else ''


def fast_forward_refspecs(refspecs: Sequence[str]) -> list[str]:
    """Returns the refspecs into refs/remotes/, without force."""
    positive: list[str] = []
    negative: list[str] = []
    for refspec in refspecs:
        if refspec.startswith('^'):
            negative.append(refspec)
            continue
        source, colon, destination = refspec.removeprefix('+').partition(':')
        if colon and destination.startswith('refs/remotes/'):
            positive.append(f'{source}:{destination}')
    return positive + negative if positive else []


def common_dir(path: Path, env: dict[str, str]) -> Path | None:
    try:
        result = subprocess.run(  # noqa: S603
            [  # noqa: S607
                'git',
                '-C',
                str(path),
                'rev-parse',
                '--path-format=absolute',
                '--git-common-dir',
            ],
            env=env,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=LOCAL_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return Path(result.stdout.strip()).resolve()


def excluded_repos(env: dict[str, str]) -> tuple[set[Path], set[Path]]:
    """Returns the paths and git common dirs of the repositories of wlr-update.

    wlr-update moves these repositories only to commits with a trusted
    signature, so this tool must not move them.
    """
    home = Path.home()
    candidates = [home / '.wlrenv', home / '.wlrenv-private']
    for name in ('WLR_ENV_PATH', 'PRIVATE_ENV_PATH'):
        if os.environ.get(name):
            candidates.append(Path(os.environ[name]))
    paths: set[Path] = set()
    common_dirs: set[Path] = set()
    for candidate in candidates:
        paths.add(candidate.resolve())
        if not candidate.is_dir():
            continue
        found = common_dir(candidate, env)
        if found is None:
            # Without the common dir, a linked worktree of this repository
            # is not excluded, so stop.
            raise GitError(f'cannot read the git common dir of {candidate}')
        common_dirs.add(found)
    return paths, common_dirs


def registered_repos(env: dict[str, str]) -> list[Path]:
    result = subprocess.run(
        ['git', 'config', '--type=path', '--get-all', 'maintenance.repo'],  # noqa: S607
        env=env,
        cwd='/',
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode not in (0, 1):
        raise GitError(last_line(result.stderr) or 'cannot read maintenance.repo')
    return [Path(line) for line in result.stdout.splitlines() if line]


@contextmanager
def run_lock() -> Generator[bool]:
    directory = Path.home() / '.local/state/wlrenv'
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / 'git-fastforward.lock').open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def update_repo(
    path: Path,
    env: dict[str, str],
    excluded: tuple[set[Path], set[Path]],
    dry_run: bool,
    verbose: bool,
) -> None:
    repo = Repo(path, env, dry_run, verbose)
    if not path.is_dir():
        repo.warn('not a directory, skipped')
        return
    found = common_dir(path, env)
    if found is None:
        repo.warn('not a git repository, skipped')
        return
    excluded_paths, excluded_common_dirs = excluded
    if path.resolve() in excluded_paths or found in excluded_common_dirs:
        repo.note('wlr-update updates this repository, skipped')
        return
    if repo.config('--type=bool', OPT_OUT_KEY) == ['false']:
        repo.note(f'{OPT_OUT_KEY} is false, skipped')
        return
    try:
        repo.update()
    except GitError as error:
        repo.warn(f'stopped: {error}')
    except subprocess.TimeoutExpired as error:
        repo.warn(f'stopped: git took more than {error.timeout} s')


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='wlr-git-fastforward',
        description=(
            'Fast-forward the remote-tracking branches, the local branches, and '
            'the clean worktrees of git repositories. Without REPO, update the '
            'repositories in maintenance.repo.'
        ),
    )
    parser.add_argument('repos', metavar='REPO', nargs='*', type=Path)
    parser.add_argument(
        '-n',
        '--dry-run',
        action='store_true',
        help='show changes, but do not make them',
    )
    parser.add_argument(
        '-v',
        '--verbose',
        action='store_true',
        help='also show what is skipped, and why',
    )
    args = parser.parse_args(argv)
    env = git_env()
    try:
        repos = [path.absolute() for path in args.repos] or registered_repos(env)
    except GitError as error:
        print(f'wlr-git-fastforward: {error}', file=sys.stderr)
        return 1
    with run_lock() as locked:
        if not locked:
            print('wlr-git-fastforward: another run is in progress, stopped')
            return 0
        try:
            excluded = excluded_repos(env)
        except GitError as error:
            print(f'wlr-git-fastforward: {error}', file=sys.stderr)
            return 1
        for path in repos:
            update_repo(path, env, excluded, args.dry_run, args.verbose)
    return 0


if __name__ == '__main__':
    sys.exit(main())
