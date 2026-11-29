import os
import pty
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
FWD = REPO / "bin/ssh/wlr-fwd"
SK_HELPER = REPO / "bin/ssh/wlr-sk-helper"
SSH_ADD = REPO / "bin/ssh/wlr-ssh-add"
ATTACH = REPO / "bin/tmux/wlr-tmux-attach"
TMUX_CONF = REPO / "dotfiles/.tmux.conf"


class Sockets:
    def __init__(self, base: Path) -> None:
        self.base = base
        self.listeners: list[socket.socket] = []

    def make(self, name: str) -> Path:
        path = self.base / name
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(path))
        listener.listen()
        self.listeners.append(listener)
        return path


@pytest.fixture
def sockets(tmp_path: Path) -> Iterator[Sockets]:
    # A short directory, because Unix socket paths are limited to about 100 bytes.
    base = Path(f"/tmp/wlr-fwd-test-{os.getpid()}-{tmp_path.name[-8:]}")  # noqa: S108
    base.mkdir(mode=0o700)
    result = Sockets(base)
    yield result
    for listener in result.listeners:
        listener.close()
    shutil.rmtree(base, ignore_errors=True)


@pytest.fixture
def env(
    tmp_path: Path, sockets: Sockets, monkeypatch: pytest.MonkeyPatch
) -> dict[str, str]:
    for name in (
        "TMUX",
        "TMUX_PANE",
        "SSH_CONNECTION",
        "SSH_CLIENT",
        "SSH_TTY",
        "SSH_AUTH_SOCK",
        "WLR_FWD_GPG_SOCK",
        "WLR_FWD_KIND",
    ):
        monkeypatch.delenv(name, raising=False)
    home = tmp_path / "home"
    home.mkdir()
    (home / ".wlrenv").symlink_to(REPO)
    tmux_tmpdir = sockets.base / "tmux"
    tmux_tmpdir.mkdir()
    values = {
        "HOME": str(home),
        "TMUX_TMPDIR": str(tmux_tmpdir),
        "WLR_FWD_DIR": str(tmp_path / "state"),
        "WLR_FWD_LOCAL_SSH": str(sockets.make("local-ssh")),
        "WLR_FWD_LOCAL_SSH_FWD": str(sockets.make("local-ssh-fwd")),
        "WLR_FWD_LOCAL_GPG": str(sockets.make("local-gpg")),
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return values


def fwd(*args: str, extra: dict[str, str] | None = None) -> str:
    environment = dict(os.environ)
    environment.update(extra or {})
    return subprocess.run(  # noqa: S603
        [str(FWD), *args],
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def state(env: dict[str, str], name: str) -> str:
    return os.readlink(Path(env["WLR_FWD_DIR"]) / name)


def wait_for(condition: Callable[[], bool], timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        time.sleep(0.1)


def test_no_client_selects_local(env: dict[str, str]) -> None:
    fwd("select")
    assert state(env, "ssh-agent.sock") == env["WLR_FWD_LOCAL_SSH"]
    assert state(env, "ssh-agent-fwd.sock") == env["WLR_FWD_LOCAL_SSH_FWD"]
    assert state(env, "gpg-agent.sock") == env["WLR_FWD_LOCAL_GPG"]
    assert fwd("kind", extra={"TMUX": "x"}) == "local"


def test_session_selects_its_forwards_and_reverts(
    env: dict[str, str], sockets: Sockets
) -> None:
    agent = sockets.make("remote-agent")
    gpg = sockets.make("remote-gpg")
    session = subprocess.Popen(["sleep", "60"])  # noqa: S607
    try:
        fwd(
            "session-start",
            str(session.pid),
            extra={
                "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22",
                "SSH_AUTH_SOCK": str(agent),
                "WLR_FWD_GPG_SOCK": str(gpg),
            },
        )
        assert state(env, "ssh-agent.sock") == str(agent)
        assert state(env, "ssh-agent-fwd.sock") == str(agent)
        assert state(env, "gpg-agent.sock") == str(gpg)
        assert fwd("kind", extra={"TMUX": "x"}) == "remote"
        fwd("session-end", str(session.pid))
        assert state(env, "ssh-agent.sock") == env["WLR_FWD_LOCAL_SSH"]
        assert fwd("kind", extra={"TMUX": "x"}) == "local"
    finally:
        session.kill()
        session.wait()


def test_dead_session_is_dropped(env: dict[str, str], sockets: Sockets) -> None:
    agent = sockets.make("remote-agent")
    session = subprocess.Popen(["sleep", "60"])  # noqa: S607
    fwd(
        "session-start",
        str(session.pid),
        extra={"SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22", "SSH_AUTH_SOCK": str(agent)},
    )
    session.kill()
    session.wait()
    fwd("select")
    assert state(env, "ssh-agent.sock") == env["WLR_FWD_LOCAL_SSH"]


def test_mosh_client_gets_no_agent(env: dict[str, str]) -> None:
    session = subprocess.Popen(["sleep", "60"])  # noqa: S607
    try:
        fwd(
            "session-start",
            str(session.pid),
            extra={"SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22", "WLR_FWD_KIND": "none"},
        )
        none = str(Path(env["WLR_FWD_DIR"]) / "no-agent")
        assert state(env, "ssh-agent.sock") == none
        assert state(env, "gpg-agent.sock") == none
        assert fwd("kind", extra={"TMUX": "x"}) == "none"
    finally:
        session.kill()
        session.wait()


def test_remote_without_forwards_gets_no_agent(env: dict[str, str]) -> None:
    assert (
        fwd(
            "kind",
            extra={"SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22"},
        )
        == "remote"
    )
    result = subprocess.run(  # noqa: S603
        [str(FWD), "forward-socket"],
        env={**os.environ, "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22"},
        capture_output=True,
    )
    assert result.returncode != 0


def test_plain_ssh_shell_forwards_its_own_agent(
    env: dict[str, str], sockets: Sockets
) -> None:
    agent = sockets.make("remote-agent")
    gpg = sockets.make("remote-gpg")
    extra = {
        "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22",
        "SSH_AUTH_SOCK": str(agent),
        "WLR_FWD_GPG_SOCK": str(gpg),
    }
    assert fwd("forward-socket", extra=extra) == str(agent)
    assert fwd("gpg-forward-socket", "example", extra=extra) == str(gpg)


def test_gpg_forward_follows_selection(
    env: dict[str, str], sockets: Sockets, tmp_path: Path
) -> None:
    pass_fwd_socket = sockets.make("pass-fwd-example")
    tools = tmp_path / "tools"
    tools.mkdir()
    stub = tools / "wlr-pass-fwd"
    stub.write_text(f"#!/bin/sh\necho {pass_fwd_socket}\n")
    stub.chmod(0o755)
    path = {"PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}
    fwd("select")
    link = fwd("gpg-forward-socket", "example", extra=path)
    assert os.readlink(link) == str(pass_fwd_socket)

    gpg = sockets.make("remote-gpg")
    session = subprocess.Popen(["sleep", "60"])  # noqa: S607
    try:
        fwd(
            "session-start",
            str(session.pid),
            extra={
                "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22",
                "WLR_FWD_GPG_SOCK": str(gpg),
            },
        )
        assert os.readlink(link) == str(gpg)
    finally:
        session.kill()
        session.wait()
    fwd("select")
    assert os.readlink(link) == str(pass_fwd_socket)


def test_sk_helper_refuses_for_remote_selection(env: dict[str, str]) -> None:
    state_dir = Path(env["WLR_FWD_DIR"])
    state_dir.mkdir()
    (state_dir / "kind").write_text("remote\n")
    result = subprocess.run(  # noqa: S603
        [str(SK_HELPER)],
        env={**os.environ, "TMUX": "x"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert "connected from another machine" in result.stderr


def start_agent(
    path: Path, extra: dict[str, str] | None = None
) -> subprocess.Popen[bytes]:
    agent = subprocess.Popen(  # noqa: S603
        ["ssh-agent", "-D", "-a", str(path)],  # noqa: S607
        env={**os.environ, **(extra or {})},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    wait_for(path.is_socket)
    return agent


def test_ssh_add_loads_both_agents_with_one_prompt(
    tmp_path: Path, sockets: Sockets
) -> None:
    local_path = sockets.base / "agent-local"
    forwarding_path = sockets.base / "agent-fwd"
    deny = tmp_path / "deny"
    deny.write_text("#!/bin/sh\nexit 1\n")
    deny.chmod(0o755)
    local = start_agent(local_path)
    # The forwarding agent asks before each use; this one always denies.
    forwarding = start_agent(
        forwarding_path, {"SSH_ASKPASS": str(deny), "SSH_ASKPASS_REQUIRE": "force"}
    )
    try:
        key = tmp_path / "key"
        subprocess.run(  # noqa: S603
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "secret", "-f", str(key)],  # noqa: S607
            check=True,
        )
        prompts = tmp_path / "prompts"
        askpass = tmp_path / "askpass"
        askpass.write_text(f"#!/bin/sh\necho \"$1\" >>{prompts}\necho secret\n")
        askpass.chmod(0o755)
        environment = {
            **os.environ,
            "WLR_FWD_DIR": str(tmp_path / "state"),
            "WLR_FWD_LOCAL_SSH": str(local_path),
            "WLR_FWD_LOCAL_SSH_FWD": str(forwarding_path),
            "SSH_ASKPASS": str(askpass),
            "WAYLAND_DISPLAY": "wayland-test",
        }
        for name in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "TMUX"):
            environment.pop(name, None)
        subprocess.run([str(SSH_ADD), str(key)], env=environment, check=True)  # noqa: S603
        assert len(prompts.read_text().splitlines()) == 1
        # A second run finds the key in both agents and does not ask.
        subprocess.run([str(SSH_ADD), str(key)], env=environment, check=True)  # noqa: S603
        assert len(prompts.read_text().splitlines()) == 1

        payload = tmp_path / "payload"
        payload.write_text("data")
        public = f"{key}.pub"

        def sign_with(agent: Path) -> int:
            return subprocess.run(  # noqa: S603
                [  # noqa: S607
                    "ssh-keygen",
                    "-Y",
                    "sign",
                    "-n",
                    "git",
                    "-f",
                    public,
                    "-U",
                    str(payload),
                ],
                env={**os.environ, "SSH_AUTH_SOCK": str(agent)},
                capture_output=True,
            ).returncode

        assert sign_with(local_path) == 0
        (tmp_path / "payload.sig").unlink()
        assert sign_with(forwarding_path) != 0
    finally:
        local.kill()
        forwarding.kill()
        local.wait()
        forwarding.wait()


def test_ssh_add_wrong_passphrase_gives_up(tmp_path: Path, sockets: Sockets) -> None:
    local_path = sockets.base / "agent-local"
    local = start_agent(local_path)
    try:
        key = tmp_path / "key"
        subprocess.run(  # noqa: S603
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "secret", "-f", str(key)],  # noqa: S607
            check=True,
        )
        askpass = tmp_path / "askpass"
        askpass.write_text("#!/bin/sh\necho wrong\n")
        askpass.chmod(0o755)
        environment = {
            **os.environ,
            "WLR_FWD_DIR": str(tmp_path / "state"),
            "WLR_FWD_LOCAL_SSH": str(local_path),
            "WLR_FWD_LOCAL_SSH_FWD": str(sockets.base / "missing"),
            "SSH_ASKPASS": str(askpass),
            "WAYLAND_DISPLAY": "wayland-test",
        }
        for name in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "TMUX"):
            environment.pop(name, None)
        result = subprocess.run(  # noqa: S603
            [str(SSH_ADD), str(key)],
            env=environment,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 1
        assert "wrong passphrase" in result.stderr
    finally:
        local.kill()
        local.wait()


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_tmux_hooks_follow_attached_clients(
    env: dict[str, str], sockets: Sockets
) -> None:
    agent = sockets.make("remote-agent")
    tmux = shutil.which("tmux")
    assert tmux is not None
    server = ["tmux", "-f", str(TMUX_CONF)]
    subprocess.run([*server, "new-session", "-d", "-s", "base"], check=True)  # noqa: S603
    try:
        wait_for(lambda: (Path(env["WLR_FWD_DIR"]) / "kind").exists())
        assert (
            subprocess.run(  # noqa: S603
                [tmux, "show-environment", "-g", "SSH_AUTH_SOCK"],
                capture_output=True,
                text=True,
            ).stdout.strip()
            == f"SSH_AUTH_SOCK={env['WLR_FWD_DIR']}/ssh-agent.sock"
        )

        def attach(extra: dict[str, str]) -> tuple[subprocess.Popen[bytes], int]:
            leader, follower = pty.openpty()
            client = subprocess.Popen(  # noqa: S603
                [str(ATTACH), "-A", "-s", "base"],
                env={**os.environ, "TERM": "xterm-256color", **extra},
                stdin=follower,
                stdout=follower,
                stderr=follower,
                start_new_session=True,
            )
            os.close(follower)
            return client, leader

        remote, remote_pty = attach(
            {"SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22", "SSH_AUTH_SOCK": str(agent)}
        )
        wait_for(lambda: state(env, "ssh-agent.sock") == str(agent))
        # The client's own environment has no per-connection variables.
        with open(f"/proc/{remote.pid}/environ", "rb") as environ:
            assert b"SSH_CONNECTION=" not in environ.read()

        local, local_pty = attach({})
        wait_for(lambda: state(env, "ssh-agent.sock") == env["WLR_FWD_LOCAL_SSH"])

        local.terminate()
        local.wait()
        os.close(local_pty)
        wait_for(lambda: state(env, "ssh-agent.sock") == str(agent))

        remote.terminate()
        remote.wait()
        os.close(remote_pty)
        wait_for(lambda: state(env, "ssh-agent.sock") == env["WLR_FWD_LOCAL_SSH"])
    finally:
        subprocess.run([tmux, "kill-server"], check=False)  # noqa: S603


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
