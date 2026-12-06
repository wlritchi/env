"""The environment that shells, niri, and the systemd user manager get
(docs/specs/2026-12-06-service-environment-design.md).

Shells never import into systemd or dbus. wlr-niri-session imports only the logind variables, and
wlr-niri-exec gives niri the environment of a login shell. Fake systemctl and
dbus-update-activation-environment commands record what they get.
"""

import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
WAYLAND_BIN = REPO / "bin/wayland"
BASH = shutil.which("bash") or "/bin/bash"

# Writes one line for each call: the arguments, and NAME=VALUE for each argument that is a variable
# name. `is-active` fails unless FAKE_NIRI_ACTIVE is set.
FAKE_COMMAND = """#!{bash}
{{
    line=()
    for arg in "$@"; do
        if [[ $arg =~ ^[A-Z_][A-Z0-9_]*$ ]]; then
            line+=("$arg=${{!arg-}}")
        else
            line+=("$arg")
        fi
    done
    printf '%s\\n' "${{line[*]}}"
}} >>"{log}"
for arg in "$@"; do
    [ "$arg" = is-active ] && [ -z "${{FAKE_NIRI_ACTIVE:-}}" ] && exit 3
done
exit 0
"""

HOST_ENV = {
    "WAYLAND_DISPLAY": "wayland-1",
    "NIRI_SOCKET": "/run/user/1000/niri.sock",
    "XDG_CURRENT_DESKTOP": "niri",
    "WLR_ENV_PATH": str(REPO),
    "EDITOR": "vim",
}

# Variables of a shell: a xonsh shell in a worktree with a temporary venv.
SHELL_ENV = {
    "XONSH_INTERACTIVE": "1",
    "VIRTUAL_ENV": "/home/user/.cache/uv/builds-v0/.tmpABCDEF",
    "CLAUDE_CODE_SESSION_ID": "00000000",
    "WLR_ENV_PATH": "/home/user/.wlrenv/.claude/worktrees/removed",
    "TERM": "bogus-term",
}

# The logind variables of a login on a virtual terminal.
LOGIN_ENV = {
    "XDG_SESSION_ID": "3",
    "XDG_SEAT": "seat0",
    "XDG_SESSION_CLASS": "user",
}


@pytest.fixture
def stubs(tmp_path: Path) -> Iterator[Path]:
    """A directory with fake systemd and dbus commands; each one appends to NAME.log."""
    stub_dir = tmp_path / "stubs"
    stub_dir.mkdir()
    for name in ("dbus-update-activation-environment", "systemctl"):
        stub = stub_dir / name
        stub.write_text(FAKE_COMMAND.format(bash=BASH, log=tmp_path / f"{name}.log"))
        stub.chmod(0o755)
    yield stub_dir


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    return path


def calls(tmp_path: Path, command: str) -> list[str] | None:
    log = tmp_path / f"{command}.log"
    return log.read_text().splitlines() if log.exists() else None


def push(tmp_path: Path, home: Path, path: str, extra: dict[str, str]) -> None:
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
        [BASH, "-c", f'. "{REPO}/lib/wlr-tmux.bash"; wlr_push_tmux_host_env'],
        env=environment,
        check=True,
        timeout=30,
    )


def parse_env(output: bytes) -> dict[str, str]:
    entries = [entry.decode() for entry in output.split(b"\0") if entry]
    return dict(entry.split("=", 1) for entry in entries)


@pytest.mark.parametrize("first_shell", [None, "", "y"])
def test_local_shell_does_not_import(
    tmp_path: Path, home: Path, stubs: Path, first_shell: str | None
) -> None:
    extra = {**HOST_ENV, **SHELL_ENV}
    if first_shell is not None:
        extra["WLR_FIRST_SHELL"] = first_shell
    push(tmp_path, home, f"{stubs}:/usr/bin:/bin", extra)
    assert calls(tmp_path, "dbus-update-activation-environment") is None
    assert calls(tmp_path, "systemctl") is None


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_local_shell_updates_host_variables_of_tmux(
    tmp_path: Path, home: Path, stubs: Path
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
            home,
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
        assert calls(tmp_path, "systemctl") is None
    finally:
        subprocess.run(
            ["tmux", "kill-server"],  # noqa: S607
            env=tmux_env,
            check=False,
            capture_output=True,
        )
        shutil.rmtree(tmux_tmpdir, ignore_errors=True)


def test_canonical_env_leaves_out_local_variables(tmp_path: Path, home: Path) -> None:
    fnm_dir = tmp_path / "fnm_multishells/123_456/bin"
    result = subprocess.run(  # noqa: S603
        [BASH, "-c", f'. "{REPO}/lib/wlr-tmux.bash"; wlr_canonical_env'],
        env={
            "HOME": str(home),
            "PATH": f"{fnm_dir}:{os.environ['PATH']}",
            "SSH_AUTH_SOCK": "/tmp/agent.sock",  # noqa: S108
            "WLR_FWD_KIND": "local",
            "FNM_MULTISHELL_PATH": str(fnm_dir.parent),
            "TERM": "xterm",
        },
        check=True,
        capture_output=True,
        timeout=60,
    )
    values = parse_env(result.stdout)
    assert values["WLR_ENV_PATH"] == str(REPO)
    assert str(REPO / "bin/tmux") in values["PATH"].split(":")
    assert "fnm_multishells" not in values["PATH"]
    for name in ("SSH_AUTH_SOCK", "WLR_FWD_KIND", "FNM_MULTISHELL_PATH", "TERM"):
        assert name not in values
    assert "WLR_ENV_ONLY" not in values


def test_niri_exec_adds_login_environment_in_the_same_process(home: Path) -> None:
    service_env = {
        "HOME": str(home),
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "NOTIFY_SOCKET": "/run/user/1000/systemd/notify",
        "INVOCATION_ID": "0123456789abcdef",
        "XDG_SESSION_ID": "3",
    }
    process = subprocess.Popen(  # noqa: S603
        [WAYLAND_BIN / "wlr-niri-exec", BASH, "-c", 'printf "%s\\0" "pid=$$"; env -0'],
        env=service_env,
        stdout=subprocess.PIPE,
    )
    output, _ = process.communicate(timeout=60)
    assert process.returncode == 0
    values = parse_env(output)
    assert values.pop("pid") == str(process.pid)
    # The variables of the service stay.
    for name, value in service_env.items():
        if name != "PATH":
            assert values[name] == value
    assert values["WLR_ENV_PATH"] == str(REPO)
    path = values["PATH"].split(":")
    assert str(REPO / "bin/wayland") in path
    assert "/usr/bin" in path
    assert "WLR_ENV_ONLY" not in values


def niri_session(home: Path, stubs: Path, extra: dict[str, str], script: str) -> int:
    environment = {
        "HOME": str(home),
        "PATH": f"{stubs}:/usr/bin:/bin",
        **HOST_ENV,
        **SHELL_ENV,
        **extra,
    }
    return subprocess.run(  # noqa: S603
        [WAYLAND_BIN / script],
        env=environment,
        check=False,
        timeout=30,
    ).returncode


@pytest.mark.parametrize("script", ["wlr-niri-session", "niri-session"])
def test_niri_session_imports_only_the_login_variables(
    tmp_path: Path, home: Path, stubs: Path, script: str
) -> None:
    assert niri_session(home, stubs, LOGIN_ENV, script) == 0
    imports = calls(tmp_path, "dbus-update-activation-environment")
    assert imports == [
        "--systemd XDG_SESSION_ID=3 XDG_SEAT=seat0 XDG_SESSION_CLASS=user"
    ]
    systemctl = calls(tmp_path, "systemctl")
    assert systemctl is not None
    assert not any("import-environment" in line for line in systemctl)
    assert "--user --wait start niri.service" in systemctl
    unset = [line for line in systemctl if "unset-environment" in line]
    assert len(unset) == 1
    for name in ("WAYLAND_DISPLAY", "NIRI_SOCKET", "XDG_SESSION_ID", "XDG_SEAT"):
        assert f" {name}=" in unset[0]


def test_niri_session_falls_back_to_systemctl(
    tmp_path: Path, home: Path, stubs: Path
) -> None:
    (stubs / "dbus-update-activation-environment").unlink()
    environment = {"HOME": str(home), "PATH": str(stubs), **LOGIN_ENV}
    subprocess.run(  # noqa: S603
        [BASH, WAYLAND_BIN / "wlr-niri-session"],
        env=environment,
        check=True,
        timeout=30,
    )
    systemctl = calls(tmp_path, "systemctl")
    assert systemctl is not None
    assert (
        "--user import-environment XDG_SESSION_ID=3 XDG_SEAT=seat0 XDG_SESSION_CLASS=user"
        in systemctl
    )


def test_niri_session_does_not_start_twice(
    tmp_path: Path, home: Path, stubs: Path
) -> None:
    status = niri_session(
        home, stubs, {**LOGIN_ENV, "FAKE_NIRI_ACTIVE": "1"}, "wlr-niri-session"
    )
    assert status == 1
    assert calls(tmp_path, "dbus-update-activation-environment") is None
    systemctl = calls(tmp_path, "systemctl")
    assert systemctl is not None
    assert not any("start" in line.split() for line in systemctl)


def test_env_bash_replaces_a_missing_wlr_env_path(tmp_path: Path, home: Path) -> None:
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
