"""Repair torn tmux-resurrect pane-contents saves before a restore.

A save can tear: the archive is missing, unreadable, or has empty captures. For each pane of the
last snapshot, this takes a torn capture from the newest backup archive that has a good capture
of the same pane. See docs/specs/2026-11-29-tmux-first-use-design.md.
"""

import argparse
import io
import re
import sys
import tarfile
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

MEMBER_DIR = './pane_contents'
MEMBER_PREFIX = f'{MEMBER_DIR}/pane-'
CURRENT_ARCHIVE = 'pane_contents.tar.gz'
MIN_LINES = 3
FRACTION = 0.1
HISTORY_WINDOW = timedelta(days=1)
MAX_BACKUPS = 500

_SNAPSHOT_RE = re.compile(r'^tmux_resurrect_(\d{8}T\d{6})\.txt$')
_BACKUP_RE = re.compile(r'^pane_contents\.(\d{4}-\d{2}-\d{2}T\d{6})\.tar\.gz$')
_ESCAPE_RE = re.compile(
    r'\x1b(\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)|[@-Z\\-_])'
)


@dataclass(frozen=True)
class PaneInfo:
    window_name: str
    directory: str


@dataclass(frozen=True)
class Backup:
    path: Path
    time: datetime


@dataclass(frozen=True)
class Replacement:
    pane_id: str
    backup: Path
    old_lines: int
    new_lines: int


def read_snapshot(path: Path) -> dict[str, PaneInfo]:
    """Return the panes of a resurrect snapshot, by pane ID (SESSION:WINDOW.PANE)."""
    window_names: dict[tuple[str, str], str] = {}
    pane_dirs: dict[str, tuple[str, str, str]] = {}
    for line in path.read_text(errors='replace').splitlines():
        fields = line.split('\t')
        if fields[0] == 'window' and len(fields) >= 4:
            window_names[(fields[1], fields[2])] = fields[3].removeprefix(':')
        elif fields[0] == 'pane' and len(fields) >= 8:
            pane_id = f'{fields[1]}:{fields[2]}.{fields[5]}'
            pane_dirs[pane_id] = (fields[1], fields[2], fields[7].removeprefix(':'))
    return {
        pane_id: PaneInfo(window_names.get((session, window), ''), directory)
        for pane_id, (session, window, directory) in pane_dirs.items()
    }


def read_archive(path: Path) -> dict[str, bytes] | None:
    """Return the captures in a pane-contents archive by pane ID, or None if it is unreadable."""
    captures: dict[str, bytes] = {}
    try:
        with tarfile.open(path, 'r:gz') as archive:
            for member in archive:
                if not member.isfile() or not member.name.startswith(MEMBER_PREFIX):
                    continue
                extracted = archive.extractfile(member)
                if extracted is not None:
                    captures[member.name.removeprefix(MEMBER_PREFIX)] = extracted.read()
    except (OSError, EOFError, tarfile.TarError):
        return None
    return captures


def count_lines(capture: bytes | None) -> int:
    """Count the lines that have text other than white space and terminal escapes."""
    if not capture:
        return 0
    text = _ESCAPE_RE.sub('', capture.decode(errors='replace'))
    return sum(1 for line in text.splitlines() if line.strip())


def is_torn(lines: int, history_max: int) -> bool:
    return lines < max(MIN_LINES, FRACTION * history_max)


def list_backups(resurrect_dir: Path) -> list[Backup]:
    """Return the backup archives, newest first."""
    backups = []
    for path in resurrect_dir.iterdir():
        match = _BACKUP_RE.match(path.name)
        if match:
            backups.append(Backup(path, datetime.strptime(match[1], '%Y-%m-%dT%H%M%S')))
    return sorted(backups, key=lambda backup: backup.time, reverse=True)


def list_snapshots(resurrect_dir: Path) -> list[tuple[datetime, Path]]:
    """Return the snapshots, oldest first."""
    snapshots = []
    for path in resurrect_dir.iterdir():
        match = _SNAPSHOT_RE.match(path.name)
        if match:
            snapshots.append((datetime.strptime(match[1], '%Y%m%dT%H%M%S'), path))
    return sorted(snapshots)


def fix_last_link(resurrect_dir: Path) -> None:
    """Remove empty files, and point a missing or broken `last` link at the newest snapshot."""
    for path in resurrect_dir.iterdir():
        if path.is_file() and not path.is_symlink() and path.stat().st_size == 0:
            path.unlink()
    last = resurrect_dir / 'last'
    if last.is_file():
        return
    snapshots = list_snapshots(resurrect_dir)
    if not snapshots:
        return
    last.unlink(missing_ok=True)
    last.symlink_to(snapshots[-1][1].name)
    print(f'pointed last at {snapshots[-1][1].name}')


class _SnapshotIndex:
    """The snapshot that was `last` when a backup was made: the newest one not after it."""

    def __init__(self, snapshots: list[tuple[datetime, Path]]) -> None:
        self._snapshots = snapshots
        self._cache: dict[Path, dict[str, PaneInfo]] = {}

    def at(self, time: datetime) -> dict[str, PaneInfo]:
        chosen = None
        for snapshot_time, path in self._snapshots:
            if snapshot_time > time:
                break
            chosen = path
        if chosen is None:
            return {}
        if chosen not in self._cache:
            self._cache[chosen] = read_snapshot(chosen)
        return self._cache[chosen]


def _history_max(
    backups: Iterable[Backup], pane_ids: set[str], since: datetime
) -> dict[str, int]:
    history: dict[str, int] = dict.fromkeys(pane_ids, 0)
    for backup in backups:
        if backup.time < since:
            break
        captures = read_archive(backup.path) or {}
        for pane_id in pane_ids:
            history[pane_id] = max(history[pane_id], count_lines(captures.get(pane_id)))
    return history


def find_replacements(
    resurrect_dir: Path,
) -> tuple[dict[str, bytes], list[Replacement]]:
    """Return the current captures and the replacements for the torn ones."""
    last = resurrect_dir / 'last'
    if not last.is_file():
        return {}, []
    panes = read_snapshot(last)
    current_path = resurrect_dir / CURRENT_ARCHIVE
    current = read_archive(current_path) or {}
    reference = (
        datetime.fromtimestamp(current_path.stat().st_mtime)
        if current_path.exists()
        else datetime.now()
    )

    backups = list_backups(resurrect_dir)[:MAX_BACKUPS]
    history = _history_max(backups, set(panes), reference - HISTORY_WINDOW)
    lines_now = {pane_id: count_lines(current.get(pane_id)) for pane_id in panes}
    torn = {
        pane_id for pane_id in panes if is_torn(lines_now[pane_id], history[pane_id])
    }

    snapshots = _SnapshotIndex(list_snapshots(resurrect_dir))
    replacements: list[Replacement] = []
    for backup in backups:
        if not torn:
            break
        backup_panes = snapshots.at(backup.time)
        candidates = {
            pane_id for pane_id in torn if backup_panes.get(pane_id) == panes[pane_id]
        }
        if not candidates:
            continue
        captures = read_archive(backup.path) or {}
        for pane_id in candidates:
            lines = count_lines(captures.get(pane_id))
            if is_torn(lines, history[pane_id]):
                continue
            current[pane_id] = captures[pane_id]
            replacements.append(
                Replacement(pane_id, backup.path, lines_now[pane_id], lines)
            )
            torn.discard(pane_id)
    return current, replacements


def write_archive(path: Path, captures: dict[str, bytes]) -> None:
    """Write captures in the layout of resurrect, which extracts the archive with tar."""
    with tarfile.open(path, 'w:gz') as archive:
        directory = tarfile.TarInfo(MEMBER_DIR)
        directory.type = tarfile.DIRTYPE
        directory.mode = 0o700
        archive.addfile(directory)
        for pane_id, capture in sorted(captures.items()):
            info = tarfile.TarInfo(f'{MEMBER_PREFIX}{pane_id}')
            info.size = len(capture)
            info.mode = 0o600
            archive.addfile(info, io.BytesIO(capture))


def repair(resurrect_dir: Path, *, dry_run: bool = False) -> list[Replacement]:
    """Repair the pane contents for the next restore; return what was replaced."""
    if not dry_run:
        fix_last_link(resurrect_dir)
    captures, replacements = find_replacements(resurrect_dir)
    for replacement in replacements:
        print(
            f'pane {replacement.pane_id}: {replacement.old_lines} lines, '
            f'took {replacement.new_lines} lines from {replacement.backup.name}'
        )
    if dry_run or not replacements:
        return replacements
    current_path = resurrect_dir / CURRENT_ARCHIVE
    new_path = resurrect_dir / f'{CURRENT_ARCHIVE}.new'
    write_archive(new_path, captures)
    if current_path.exists():
        stamp = datetime.now().strftime('%Y-%m-%dT%H%M%S')
        current_path.rename(resurrect_dir / f'pane_contents.torn.{stamp}.tar.gz')
    new_path.rename(current_path)
    return replacements


def default_resurrect_dir() -> Path:
    data_dir = Path.home() / '.local/share/tmux/resurrect'
    return data_dir if data_dir.is_dir() else Path.home() / '.tmux/resurrect'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or '').partition('\n')[0])
    parser.add_argument('--resurrect-dir', type=Path, default=None)
    parser.add_argument('--dry-run', action='store_true', help='report only')
    args = parser.parse_args(argv)
    resurrect_dir: Path = args.resurrect_dir or default_resurrect_dir()
    if not resurrect_dir.is_dir():
        print(f'no resurrect directory at {resurrect_dir}', file=sys.stderr)
        return 0
    repair(resurrect_dir, dry_run=args.dry_run)
    return 0


if __name__ == '__main__':
    sys.exit(main())
