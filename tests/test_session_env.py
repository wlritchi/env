"""The environment that env.bash gives the systemd user manager, dbus, and tmux.

Only the first shell (the login shell that starts the graphical session) imports into systemd and
dbus. Fake dbus-update-activation-environment and systemctl commands record what they get.
"""

import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash") or "/bin/bash"

FAKE_IMPORT = """#!{bash}
for arg in "$@"; do
    if [[ $arg =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
        printf '%s=%s\\n' "$arg" "${{!arg}}"
    else
        printf '%s\\n' "$arg"
    fi
done >"{log}"
"""

HOST_ENV = {
    "WAYLAND_DISPLAY": "wayland-1",
    "NIRI_SOCKET": "/run/user/1000/niri.sock",
    "XDG_CURRENT_DESKTOP": "niri",
    "WLR_ENV_PATH": str(REPO),
    "EDITOR": "vim",
}

# Variables of a shell that is not the first shell: a xonsh shell in a worktree with a temporary venv.
SHELL_ENV = {
    "XONSH_INTERACTIVE": "1",
    "VIRTUAL_ENV": "/home/user/.cache/uv/builds-v0/.tmpABCDEF",
    "CLAUDE_CODE_SESSION_ID": "00000000",
    "WLR_ENV_PATH": "/home/user/.wlrenv/.claude/worktrees/removed",
    "TERM": "bogus-term",
}


@pytest.fixture
def stubs(tmp_path: Path) -> Iterator[Path]:
    """A directory with fake import commands; each one writes its arguments to NAME.log."""
    stub_dir = tmp_path / "stubs"
    stub_dir.mkdir()
    for name in ("dbus-update-activation-environment", "systemctl"):
        stub = stub_dir / name
        stub.write_text(FAKE_IMPORT.format(bash=BASH, log=tmp_path / f"{name}.log"))
        stub.chmod(0o755)
    yield stub_dir


def push(tmp_path: Path, path: str, extra: dict[str, str]) -> None:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    tmux_tmpdir = tmp_path / "tmux"
    tmux_tmpdir.mkdir(exist_ok=True)
    environment = {
        "HOME": str(home),
        "PATH": path,
        "TMUX_TMPDIR": str(tmux_tmpdir),
        "SHLVL": "3",
        **extra,
    }
    subprocess.run(  # noqa: S603
        [BASH, "-c", f'. "{REPO}/lib/wlr-tmux.bash"; wlr_push_session_env'],
        env=environment,
        check=True,
        timeout=30,
    )


def imported(tmp_path: Path, command: str) -> list[str] | None:
    log = tmp_path / f"{command}.log"
    return log.read_text().splitlines() if log.exists() else None


def test_first_shell_imports_host_environment(tmp_path: Path, stubs: Path) -> None:
    push(
        tmp_path,
        f"{stubs}:/usr/bin:/bin",
        {
            **HOST_ENV,
            "WLR_FIRST_SHELL": "y",
            "SSH_AUTH_SOCK": "/tmp/agent.sock",  # noqa: S108
            "WLR_FWD_KIND": "local",
            "WLR_XONSH": "n",
        },
    )
    lines = imported(tmp_path, "dbus-update-activation-environment")
    assert lines is not None
    assert lines[0] == "--systemd"
    values = dict(line.split("=", 1) for line in lines[1:])
    for name, value in HOST_ENV.items():
        assert values[name] == value
    assert "PATH" in values
    for name in (
        "WLR_FIRST_SHELL",
        "SSH_AUTH_SOCK",
        "WLR_FWD_KIND",
        "WLR_XONSH",
        "SHLVL",
        "_",
    ):
        assert name not in values


@pytest.mark.parametrize("first_shell", [None, ""])
def test_other_local_shell_does_not_import(
    tmp_path: Path, stubs: Path, first_shell: str | None
) -> None:
    extra = {**HOST_ENV, **SHELL_ENV}
    if first_shell is not None:
        extra["WLR_FIRST_SHELL"] = first_shell
    push(tmp_path, f"{stubs}:/usr/bin:/bin", extra)
    assert imported(tmp_path, "dbus-update-activation-environment") is None
    assert imported(tmp_path, "systemctl") is None


@pytest.mark.parametrize(
    "connection",
    [
        {"TMUX": "/tmp/tmux-1000/default,1,0"},  # noqa: S108
        {"SSH_CONNECTION": "10.0.0.2 5000 10.0.0.1 22"},
    ],
)
def test_first_shell_in_tmux_or_ssh_does_not_import(
    tmp_path: Path, stubs: Path, connection: dict[str, str]
) -> None:
    push(
        tmp_path,
        f"{stubs}:/usr/bin:/bin",
        {**HOST_ENV, "WLR_FIRST_SHELL": "y", **connection},
    )
    assert imported(tmp_path, "dbus-update-activation-environment") is None


def test_first_shell_falls_back_to_systemctl(tmp_path: Path, stubs: Path) -> None:
    (stubs / "dbus-update-activation-environment").unlink()
    # Only the stubs, so that a dbus-update-activation-environment of the system is not found.
    push(tmp_path, str(stubs), {**HOST_ENV, "WLR_FIRST_SHELL": "y"})
    lines = imported(tmp_path, "systemctl")
    assert lines is not None
    assert lines[:2] == ["--user", "import-environment"]
    assert "WAYLAND_DISPLAY=wayland-1" in lines
    assert not any(line.startswith("WLR_FIRST_SHELL=") for line in lines)


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_other_local_shell_updates_host_variables_of_tmux(
    tmp_path: Path, stubs: Path
) -> None:
    tmux_tmpdir = Path(f"/tmp/wlr-session-env-{os.getpid()}-{tmp_path.name[-8:]}")  # noqa: S108
    tmux_tmpdir.mkdir(mode=0o700)
    tmux_env = {**os.environ, "TMUX_TMPDIR": str(tmux_tmpdir)}
    tmux_env.pop("TMUX", None)

    def tmux(*args: str) -> str:
        return subprocess.run(  # noqa: S603
            ["tmux", "-f", "/dev/null", *args],  # noqa: S607
            env=tmux_env,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        ).stdout.strip()

    try:
        tmux("new-session", "-d", "-s", "test")
        tmux("set-environment", "-g", "WAYLAND_DISPLAY", "wayland-0")
        push(
            tmp_path,
            f"{stubs}:{os.environ['PATH']}",
            {
                **SHELL_ENV,
                "WAYLAND_DISPLAY": "wayland-1",
                "TMUX_TMPDIR": str(tmux_tmpdir),
            },
        )
        assert (
            tmux("show-environment", "-g", "WAYLAND_DISPLAY")
            == "WAYLAND_DISPLAY=wayland-1"
        )
        assert imported(tmp_path, "dbus-update-activation-environment") is None
    finally:
        subprocess.run(
            ["tmux", "kill-server"],  # noqa: S607
            env=tmux_env,
            check=False,
            capture_output=True,
        )
        shutil.rmtree(tmux_tmpdir, ignore_errors=True)


def test_env_bash_replaces_a_missing_wlr_env_path(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    result = subprocess.run(  # noqa: S603
        [BASH, "-c", f'. "{REPO}/env.bash" >/dev/null 2>&1; printf %s "$WLR_ENV_PATH"'],
        env={
            "HOME": str(home),
            "PATH": os.environ["PATH"],
            "WLR_ENV_ONLY": "1",
            "WLR_ENV_PATH": str(tmp_path / "removed-worktree"),
        },
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.stdout == str(REPO)
