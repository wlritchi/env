"""tmux on first use (docs/specs/2026-11-29-tmux-first-use-design.md).

Each test runs its own tmux server (TMUX_TMPDIR) with the repo's tmux.conf and a fake restore
script in place of tmux-resurrect.
"""

import os
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
TMUX_BIN = REPO / "bin/tmux"

pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")

FAKE_RESTORE = """#!/usr/bin/env bash
set -euo pipefail
echo restore >>"{log}"
sleep 1
tmux new-session -d -s agent -n resume sh
tmux new-session -d -s busy -n job 'sleep 300'
"""


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, str]]:
    for name in (
        "TMUX",
        "TMUX_PANE",
        "INVOCATION_ID",
        "SSH_CONNECTION",
        "WLR_FWD_KIND",
    ):
        monkeypatch.delenv(name, raising=False)
    home = tmp_path / "home"
    home.mkdir()
    (home / ".wlrenv").symlink_to(REPO)
    resurrect = tmp_path / "resurrect"
    resurrect.mkdir()
    restore_log = tmp_path / "restore.log"
    restore_script = tmp_path / "fake-restore.sh"
    restore_script.write_text(FAKE_RESTORE.format(log=restore_log))
    restore_script.chmod(0o755)
    (home / ".tmux.conf").write_text(
        f"set -g @resurrect-dir '{resurrect}'\n"
        f"set -g @resurrect-restore-script-path '{restore_script}'\n"
        f"source-file '{REPO}/dotfiles/.tmux.conf'\n"
    )
    # A short directory, because Unix socket paths are limited to about 100 bytes.
    tmux_tmpdir = Path(f"/tmp/wlr-tmux-test-{os.getpid()}-{tmp_path.name[-8:]}")  # noqa: S108
    tmux_tmpdir.mkdir(mode=0o700)
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    values = {
        "HOME": str(home),
        "TMUX_TMPDIR": str(tmux_tmpdir),
        "XDG_RUNTIME_DIR": str(runtime),
        "XDG_STATE_HOME": str(tmp_path / "state"),
        "WLR_ENV_PATH": str(REPO),
        "WLR_FWD_DIR": str(tmp_path / "fwd"),
        "TERM_PROGRAM": "fake-terminal",
        "RESTORE_LOG": str(restore_log),
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    yield values
    subprocess.run(["tmux", "kill-server"], check=False, capture_output=True)  # noqa: S607
    shutil.rmtree(tmux_tmpdir, ignore_errors=True)


def run(*args: str | Path, extra: dict[str, str] | None = None) -> str:
    environment = dict(os.environ)
    environment.update(extra or {})
    return subprocess.run(  # noqa: S603
        [str(arg) for arg in args],
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    ).stdout.strip()


def tmux(*args: str) -> str:
    return run("tmux", *args)


def wait_for(condition: Callable[[], bool], timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        time.sleep(0.1)


def sessions() -> set[str]:
    return set(tmux("list-sessions", "-F", "#{session_name}").splitlines())


def window_pane(target: str) -> tuple[str, str]:
    """Return the PID and process name of the first pane of a window.

    The name comes from argv[0]. On macOS, pane_current_command comes from p_comm, which is
    "coreutils" for the Nix multicall sleep.
    """
    pid = tmux("list-panes", "-t", target, "-F", "#{pane_pid}").splitlines()[0]
    # ps fails if the pane process exits between the two commands. The name is then empty.
    args = subprocess.run(  # noqa: S603
        ["ps", "-o", "args=", "-p", pid],  # noqa: S607
        check=False,
        capture_output=True,
        text=True,
    ).stdout.split()
    return pid, Path(args[0]).name if args else ""


def restores(env: dict[str, str]) -> int:
    path = Path(env["RESTORE_LOG"])
    return len(path.read_text().splitlines()) if path.exists() else 0


def test_window_waits_for_restore_and_reuses_idle_shell(env: dict[str, str]) -> None:
    target = run(
        TMUX_BIN / "wlr-tmux-window",
        "-s",
        "agent",
        "resume",
        "--",
        "sh",
        "-c",
        "exec sleep 300",
    )
    assert target == "agent:resume"
    assert tmux("show-options", "-gqv", "@wlr-ready") == "1"
    assert restores(env) == 1
    wait_for(lambda: window_pane("=agent:resume")[1] == "sleep")
    assert not any(name.startswith("wlr-start-") for name in sessions())


def test_window_leaves_a_busy_window_alone(env: dict[str, str]) -> None:
    run(TMUX_BIN / "wlr-ensure-tmux-running")
    before = window_pane("=busy:job")
    run(
        TMUX_BIN / "wlr-tmux-window",
        "-s",
        "busy",
        "job",
        "--",
        "sh",
        "-c",
        "exec sleep 1",
    )
    assert window_pane("=busy:job") == before


def test_window_makes_a_missing_window(env: dict[str, str]) -> None:
    run(TMUX_BIN / "wlr-tmux-window", "-s", "agent", "other", "--", "sleep", "300")
    windows = tmux("list-windows", "-t", "=agent", "-F", "#{window_name}").splitlines()
    assert windows == ["resume", "other"]
    assert restores(env) == 1


def test_attach_with_a_name_makes_the_session_after_the_restore(
    env: dict[str, str],
) -> None:
    run(TMUX_BIN / "wlr-tmux-attach", "-d", "-s", "work")
    assert sessions() == {"agent", "busy", "work"}
    assert restores(env) == 1


def test_ensure_running_does_not_restore_twice(env: dict[str, str]) -> None:
    run(TMUX_BIN / "wlr-ensure-tmux-running")
    run(TMUX_BIN / "wlr-ensure-tmux-running")
    # The test home has no tpm, so source-file reports an error after it runs the file.
    subprocess.run(["tmux", "source-file", f"{env['HOME']}/.tmux.conf"], check=False)  # noqa: S603, S607
    time.sleep(0.5)
    assert restores(env) == 1
    assert sessions() == {"agent", "busy"}


def test_global_environment_is_canonical(env: dict[str, str]) -> None:
    run(TMUX_BIN / "wlr-ensure-tmux-running")
    global_env = dict(
        line.split("=", 1)
        for line in tmux("show-environment", "-g").splitlines()
        if "=" in line and not line.startswith("-")
    )
    assert "TERM_PROGRAM" not in global_env
    assert str(REPO / "bin/tmux") in global_env["PATH"].split(":")
    assert global_env["COLORTERM"] == "truecolor"


def test_host_variables_reach_shells(env: dict[str, str]) -> None:
    run(TMUX_BIN / "wlr-ensure-tmux-running")
    run(TMUX_BIN / "wlr-tmux-env", "push", extra={"WAYLAND_DISPLAY": "wayland-test"})
    tmux("set-environment", "-gr", "DISPLAY")
    exports = run(TMUX_BIN / "wlr-tmux-env", "exports").splitlines()
    assert "export WAYLAND_DISPLAY=wayland-test" in exports
    assert "unset DISPLAY" in exports

    script = f'. "{REPO}/lib/wlr-tmux-env.bash"; printf %s "$WAYLAND_DISPLAY"'
    assert run("bash", "--noprofile", "--norc", "-c", script) == "wayland-test"
    # The cache is new, so a change shows only after a minute.
    tmux("set-environment", "-g", "WAYLAND_DISPLAY", "wayland-other")
    assert run("bash", "--noprofile", "--norc", "-c", script) == "wayland-test"
    # Bash 3.2 (macOS) has no EPOCHSECONDS.
    script_32 = f"unset EPOCHSECONDS; {script}"
    assert run("bash", "--noprofile", "--norc", "-c", script_32) == "wayland-test"


def test_claude_session_start_adds_the_line_once(
    tmp_path: Path, env: dict[str, str]
) -> None:
    env_file = tmp_path / "claude-env"
    for _ in range(2):
        run(
            TMUX_BIN / "wlr-tmux-env",
            "claude-session-start",
            extra={"CLAUDE_ENV_FILE": str(env_file)},
        )
    assert env_file.read_text().splitlines() == [f'. "{REPO}/lib/wlr-tmux-env.bash"']


def test_old_server_does_not_restore_at_source_file(env: dict[str, str]) -> None:
    # A server that started without the start hook, and counts as old at once.
    run(
        "tmux",
        "-f",
        "/dev/null",
        "new-session",
        "-d",
        "-s",
        "live",
        extra={"WLR_TMUX_FRESH_SECONDS": "-1"},
    )
    restore_script = Path(env["RESTORE_LOG"]).parent / "fake-restore.sh"
    tmux("set-option", "-g", "@resurrect-restore-script-path", str(restore_script))
    subprocess.run(["tmux", "source-file", f"{env['HOME']}/.tmux.conf"], check=False)  # noqa: S603, S607
    wait_for(lambda: tmux("show-options", "-gqv", "@wlr-ready") == "1")
    assert restores(env) == 0
    assert sessions() == {"live"}


def test_window_gets_the_global_path_not_the_callers(
    tmp_path: Path, env: dict[str, str]
) -> None:
    tmux_dir = str(Path(shutil.which("tmux") or "/usr/bin/tmux").parent)
    out = tmp_path / "pane-path"
    run(
        TMUX_BIN / "wlr-tmux-window",
        "-s",
        "agent",
        "path-check",
        "--",
        "sh",
        "-c",
        f'echo "$PATH" >{out}; exec sleep 300',
        extra={"PATH": f"{tmux_dir}:/usr/bin:/bin"},
    )
    wait_for(out.exists)
    assert str(REPO / "bin/tmux") in out.read_text().strip().split(":")


def test_named_server_does_not_restore_or_select(env: dict[str, str]) -> None:
    """A test server from `tmux -L NAME` must not act on the user's sessions or agents."""
    try:
        tmux("-L", "scratch", "new-session", "-d", "-s", "mine", "sleep 300")
        # wlr-tmux-on-start would set @wlr-started and call the restore script within a second.
        time.sleep(2)
        assert tmux("-L", "scratch", "show-options", "-gqv", "@wlr-started") == ""
        assert restores(env) == 0
        assert tmux("-L", "scratch", "list-sessions", "-F", "#{session_name}") == "mine"
        assert "wlr-fwd" not in tmux("-L", "scratch", "show-hooks", "-g")
        assert not Path(env["WLR_FWD_DIR"]).exists()
        # The settings and keys still apply.
        assert tmux("-L", "scratch", "show-options", "-gv", "prefix") == "C-a"
    finally:
        subprocess.run(
            ["tmux", "-L", "scratch", "kill-server"],  # noqa: S607
            check=False,
            capture_output=True,
        )
