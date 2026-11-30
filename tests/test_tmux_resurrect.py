"""Repair of torn tmux-resurrect pane-contents saves (src/wlrenv/tmux_resurrect.py)."""

import os
from datetime import datetime, timedelta
from pathlib import Path

from wlrenv import tmux_resurrect

NOW = datetime(2026, 11, 29, 12, 0, 0)
GOOD = b"".join(f"line {n}\n".encode() for n in range(40))


def snapshot(
    directory: Path, time: datetime, panes: dict[str, tuple[str, str]]
) -> Path:
    """Write a snapshot with one pane per window; panes maps SESSION:WINDOW to (name, dir)."""
    lines = []
    for target, (window_name, pane_dir) in panes.items():
        session, window = target.split(":")
        lines.append(
            f"pane\t{session}\t{window}\t1\t:*\t0\ttitle\t:{pane_dir}\t1\tbash\t:"
        )
        lines.append(f"window\t{session}\t{window}\t:{window_name}\t1\t:*\tlayout\t:")
    path = directory / f"tmux_resurrect_{time:%Y%m%dT%H%M%S}.txt"
    path.write_text("\n".join(lines) + "\n")
    return path


def archive(path: Path, captures: dict[str, bytes], mtime: datetime) -> Path:
    tmux_resurrect.write_archive(path, captures)
    os.utime(path, (mtime.timestamp(), mtime.timestamp()))
    return path


def backup(directory: Path, time: datetime, captures: dict[str, bytes]) -> Path:
    return archive(
        directory / f"pane_contents.{time:%Y-%m-%dT%H%M%S}.tar.gz", captures, time
    )


def setup_last(
    directory: Path, panes: dict[str, tuple[str, str]], captures: dict[str, bytes]
) -> None:
    last = snapshot(directory, NOW, panes)
    (directory / "last").symlink_to(last.name)
    archive(directory / "pane_contents.tar.gz", captures, NOW)


PANES = {"main:0": ("editor", "/src"), "main:1": ("logs", "/var/log")}


def test_torn_capture_comes_from_the_newest_matching_backup(tmp_path: Path) -> None:
    older = NOW - timedelta(hours=2)
    newer = NOW - timedelta(hours=1)
    snapshot(tmp_path, older - timedelta(minutes=1), PANES)
    backup(tmp_path, older, {"main:0.0": b"old\n" * 10, "main:1.0": GOOD})
    # At the time of the newer backup, the pane main:0.0 was another window, so its capture there
    # belongs to an unrelated pane.
    snapshot(
        tmp_path, newer - timedelta(minutes=1), {**PANES, "main:0": ("shell", "/home")}
    )
    backup(tmp_path, newer, {"main:0.0": b"unrelated\n" * 10, "main:1.0": GOOD})
    setup_last(tmp_path, PANES, {"main:0.0": b"", "main:1.0": GOOD})

    replacements = tmux_resurrect.repair(tmp_path)

    assert [(r.pane_id, r.backup.name) for r in replacements] == [
        ("main:0.0", f"pane_contents.{older:%Y-%m-%dT%H%M%S}.tar.gz")
    ]
    repaired = tmux_resurrect.read_archive(tmp_path / "pane_contents.tar.gz")
    assert repaired == {"main:0.0": b"old\n" * 10, "main:1.0": GOOD}
    torn = list(tmp_path.glob("pane_contents.torn.*.tar.gz"))
    assert len(torn) == 1
    assert tmux_resurrect.read_archive(torn[0]) == {"main:0.0": b"", "main:1.0": GOOD}


def test_capture_much_shorter_than_its_history_is_torn(tmp_path: Path) -> None:
    earlier = NOW - timedelta(hours=3)
    snapshot(tmp_path, earlier - timedelta(minutes=1), PANES)
    backup(tmp_path, earlier, {"main:0.0": GOOD, "main:1.0": GOOD})
    setup_last(tmp_path, PANES, {"main:0.0": b"$ \nprompt\nagain\n", "main:1.0": GOOD})

    replacements = tmux_resurrect.repair(tmp_path)

    assert [r.pane_id for r in replacements] == ["main:0.0"]
    assert replacements[0].old_lines == 3
    assert replacements[0].new_lines == 40


def test_unreadable_archive_is_rebuilt_from_backups(tmp_path: Path) -> None:
    earlier = NOW - timedelta(minutes=30)
    snapshot(tmp_path, earlier - timedelta(minutes=1), PANES)
    backup(tmp_path, earlier, {"main:0.0": GOOD, "main:1.0": GOOD})
    setup_last(tmp_path, PANES, {})
    (tmp_path / "pane_contents.tar.gz").write_bytes(b"\x1f\x8b truncated")

    replacements = tmux_resurrect.repair(tmp_path)

    assert {r.pane_id for r in replacements} == {"main:0.0", "main:1.0"}
    assert tmux_resurrect.read_archive(tmp_path / "pane_contents.tar.gz") == {
        "main:0.0": GOOD,
        "main:1.0": GOOD,
    }


def test_nothing_changes_when_no_capture_is_torn(tmp_path: Path) -> None:
    setup_last(tmp_path, PANES, {"main:0.0": GOOD, "main:1.0": GOOD})
    before = (tmp_path / "pane_contents.tar.gz").read_bytes()

    assert tmux_resurrect.repair(tmp_path) == []
    assert (tmp_path / "pane_contents.tar.gz").read_bytes() == before
    assert not list(tmp_path.glob("pane_contents.torn.*"))


def test_dry_run_writes_nothing(tmp_path: Path) -> None:
    earlier = NOW - timedelta(hours=1)
    snapshot(tmp_path, earlier - timedelta(minutes=1), PANES)
    backup(tmp_path, earlier, {"main:0.0": GOOD, "main:1.0": GOOD})
    setup_last(tmp_path, PANES, {"main:0.0": b"", "main:1.0": GOOD})
    before = (tmp_path / "pane_contents.tar.gz").read_bytes()

    assert len(tmux_resurrect.repair(tmp_path, dry_run=True)) == 1
    assert (tmp_path / "pane_contents.tar.gz").read_bytes() == before


def test_broken_last_link_points_at_the_newest_snapshot(tmp_path: Path) -> None:
    snapshot(tmp_path, NOW - timedelta(hours=1), PANES)
    newest = snapshot(tmp_path, NOW, PANES)
    (tmp_path / "last").symlink_to("tmux_resurrect_missing.txt")
    (tmp_path / "tmux_resurrect_20260101T000000.txt").write_text("")

    tmux_resurrect.fix_last_link(tmp_path)

    assert os.readlink(tmp_path / "last") == newest.name
    assert not (tmp_path / "tmux_resurrect_20260101T000000.txt").exists()


def test_escape_sequences_do_not_count_as_text() -> None:
    assert tmux_resurrect.count_lines(b"\x1b[0m\n\x1b]0;title\x07\n  \nreal\n") == 1
