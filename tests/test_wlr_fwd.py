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
SSHX = REPO / "bin/ssh/sshx"
ATTACH = REPO / "bin/tmux/wlr-tmux-attach"
TMUX_CONF = REPO / "dotfiles/.tmux.conf"
# sshd sets SSH_TTY for a session with a terminal. This path is not a device, so it has no input
# times and the activity of a session is its start.
TTY = "/dev/pts/wlr-fwd-test"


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
        "WLR_FWD_IDENTITIES",
        "WLR_FWD_ORIGIN",
        "XDG_CONFIG_HOME",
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
        "WLR_FWD_LOG": str(tmp_path / "wlr-fwd.log"),
        "WLR_FWD_LOCAL_SSH": str(sockets.make("local-ssh")),
        "WLR_FWD_LOCAL_SSH_FWD": str(sockets.make("local-ssh-fwd")),
        "WLR_FWD_LOCAL_GPG": str(sockets.make("local-gpg")),
        "WLR_FWD_WATCH_INTERVAL": "0.2",
        "WLR_FWD_MACHINE": "here",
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
                "SSH_TTY": TTY,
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
        extra={
            "SSH_TTY": TTY,
            "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22",
            "SSH_AUTH_SOCK": str(agent),
        },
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
            extra={
                "SSH_TTY": TTY,
                "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22",
                "WLR_FWD_KIND": "none",
            },
        )
        none = str(Path(env["WLR_FWD_DIR"]) / "no-agent")
        assert state(env, "ssh-agent.sock") == none
        assert state(env, "gpg-agent.sock") == none
        assert fwd("kind", extra={"TMUX": "x"}) == "none"
    finally:
        session.kill()
        session.wait()


def test_mosh_client_uses_an_ssh_forward_from_the_same_address(
    env: dict[str, str], sockets: Sockets
) -> None:
    agent = sockets.make("forwarded")
    ssh_session = subprocess.Popen(["sleep", "60"])  # noqa: S607
    mosh = subprocess.Popen(["sleep", "60"])  # noqa: S607
    stranger = subprocess.Popen(["sleep", "60"])  # noqa: S607
    try:
        start_session(ssh_session.pid, agent, client="1.2.3.4 1")
        fwd(
            "session-start",
            str(mosh.pid),
            extra={
                "SSH_TTY": TTY,
                "SSH_CONNECTION": "1.2.3.4 2 5.6.7.8 22",
                "WLR_FWD_KIND": "none",
            },
        )
        assert selected(env) == str(mosh.pid)
        assert state(env, "ssh-agent.sock") == str(agent)
        assert fwd("kind", extra={"TMUX": "x"}) == "remote"
        assert f"agents of {ssh_session.pid}" in Path(env["WLR_FWD_LOG"]).read_text()

        # A mosh client from another address does not use that forward.
        fwd(
            "session-start",
            str(stranger.pid),
            extra={
                "SSH_TTY": TTY,
                "SSH_CONNECTION": "4.3.2.1 1 5.6.7.8 22",
                "WLR_FWD_KIND": "none",
            },
        )
        assert state(env, "ssh-agent.sock") == str(
            Path(env["WLR_FWD_DIR"]) / "no-agent"
        )
        assert fwd("kind", extra={"TMUX": "x"}) == "none"
    finally:
        for process in (ssh_session, mosh, stranger):
            process.kill()
            process.wait()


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
                "SSH_TTY": TTY,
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


def make_key(path: Path) -> str:
    subprocess.run(  # noqa: S603
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "test", "-f", str(path)],  # noqa: S607
        check=True,
    )
    return " ".join(Path(f"{path}.pub").read_text().split()[:2])


def write_order(env: dict[str, str], keys: list[Path]) -> None:
    order = Path(env["HOME"]) / ".config/wlrenv/ssh-identities"
    order.parent.mkdir(parents=True, exist_ok=True)
    order.write_text("".join(f"{key}\n" for key in keys))


def slot(env: dict[str, str], name: str) -> Path:
    return Path(env["HOME"]) / ".ssh/wlr-fwd" / name


def test_local_client_gets_local_order(env: dict[str, str], tmp_path: Path) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    make_key(first)
    make_key(second)
    write_order(env, [first, second])
    fwd("ensure")
    assert os.readlink(Path(env["HOME"]) / ".ssh/wlr-fwd") == env["WLR_FWD_DIR"]
    assert os.readlink(slot(env, "identity-1")) == str(first)
    assert os.readlink(slot(env, "identity-1.pub")) == f"{first}.pub"
    assert os.readlink(slot(env, "identity-2")) == str(second)
    assert os.readlink(slot(env, "identity-2.pub")) == f"{second}.pub"

    # A shorter order removes the slot that is no longer used.
    write_order(env, [second])
    fwd("ensure")
    assert os.readlink(slot(env, "identity-1")) == str(second)
    assert not slot(env, "identity-2").exists()
    assert not slot(env, "identity-2.pub").is_symlink()


def test_order_uses_four_slots(env: dict[str, str], tmp_path: Path) -> None:
    keys = [tmp_path / f"key{index}" for index in range(5)]
    publics = [make_key(key) for key in keys]
    write_order(env, keys)
    result = subprocess.run(  # noqa: S603
        [str(FWD), "ensure"], check=True, capture_output=True, text=True
    )
    assert "more than 4 keys" in result.stderr
    for index in range(4):
        assert os.readlink(slot(env, f"identity-{index + 1}")) == str(keys[index])
    assert not slot(env, "identity-5.pub").exists()
    assert fwd("identities") == ",".join(publics[:4])


def test_local_key_without_private_file(env: dict[str, str], tmp_path: Path) -> None:
    key = tmp_path / "agent-only"
    make_key(key)
    key.unlink()
    write_order(env, [key, tmp_path / "missing"])
    fwd("ensure")
    assert os.readlink(slot(env, "identity-1.pub")) == f"{key}.pub"
    assert not slot(env, "identity-1").is_symlink()
    assert not slot(env, "identity-2.pub").is_symlink()


def test_remote_client_gets_its_list(
    env: dict[str, str], sockets: Sockets, tmp_path: Path
) -> None:
    local = tmp_path / "local"
    make_key(local)
    write_order(env, [local])
    first = make_key(tmp_path / "remote-first")
    second = make_key(tmp_path / "remote-second")
    agent = sockets.make("remote-agent")
    session = subprocess.Popen(["sleep", "60"])  # noqa: S607
    try:
        fwd(
            "session-start",
            str(session.pid),
            extra={
                "SSH_TTY": TTY,
                "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22",
                "SSH_AUTH_SOCK": str(agent),
                "WLR_FWD_IDENTITIES": f"{first},bad 'key',{second}",
            },
        )
        assert slot(env, "identity-1.pub").read_text() == f"{first}\n"
        assert slot(env, "identity-2.pub").read_text() == f"{second}\n"
        assert not slot(env, "identity-1").is_symlink()
        assert not slot(env, "identity-2").is_symlink()
        fingerprint = subprocess.run(  # noqa: S603
            ["ssh-keygen", "-lf", str(slot(env, "identity-1.pub"))],  # noqa: S607
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        assert "ED25519" in fingerprint

        fwd("session-end", str(session.pid))
        assert os.readlink(slot(env, "identity-1")) == str(local)
        assert os.readlink(slot(env, "identity-1.pub")) == f"{local}.pub"
        assert not slot(env, "identity-2.pub").exists()
    finally:
        session.kill()
        session.wait()


@pytest.mark.parametrize(
    "extra",
    [
        {"SSH_AUTH_SOCK": ""},
        {"WLR_FWD_KIND": "none", "WLR_FWD_IDENTITIES": ""},
    ],
    ids=["remote-without-list", "mosh"],
)
def test_client_without_list_gets_local_public_keys(
    env: dict[str, str], tmp_path: Path, extra: dict[str, str]
) -> None:
    local = tmp_path / "local"
    make_key(local)
    write_order(env, [local])
    session = subprocess.Popen(["sleep", "60"])  # noqa: S607
    try:
        fwd(
            "session-start",
            str(session.pid),
            extra={"SSH_TTY": TTY, "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22", **extra},
        )
        assert os.readlink(slot(env, "identity-1.pub")) == f"{local}.pub"
        assert not slot(env, "identity-1").is_symlink()
    finally:
        session.kill()
        session.wait()


def run_sshx(args: list[str], environment: dict[str, str]) -> None:
    """Run sshx with stdin on a terminal."""
    leader, follower = pty.openpty()
    try:
        subprocess.run(  # noqa: S603
            [str(SSHX), *args],
            env=environment,
            stdin=follower,
            check=True,
            capture_output=True,
        )
    finally:
        os.close(leader)
        os.close(follower)


def test_sshx_sends_identity_order(
    env: dict[str, str], sockets: Sockets, tmp_path: Path
) -> None:
    # Keys without private files, so that wlr-ssh-add has nothing to load.
    keys = [tmp_path / "first", tmp_path / "second"]
    publics = [make_key(key) for key in keys]
    for key in keys:
        key.unlink()
    write_order(env, keys)
    tools = tmp_path / "tools"
    tools.mkdir()
    sent = tmp_path / "sent"
    stub = tools / "ssh"
    stub.write_text(
        f'#!/bin/sh\n[ "$1" = -G ] && exit 0\nprintf "%s\\0" "$@" >{sent}\n'
    )
    stub.chmod(0o755)
    run_sshx(
        ["example"], {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}
    )
    args = sent.read_text().split("\0")[:-1]
    assert args[args.index("--") + 1] == "example"
    remote_command = " ".join(args[args.index("--") + 2 :])

    # Run the remote command as the remote login shell would, on a remote with its own home.
    remote_home = tmp_path / "remote-home"
    remote_home.mkdir()
    (remote_home / ".wlrenv").symlink_to(REPO)
    seen = tmp_path / "seen"
    login_shell = tmp_path / "login-shell"
    login_shell.write_text(
        f'#!/bin/sh\ncat "$HOME/.ssh/wlr-fwd/identity-1.pub" '
        f'"$HOME/.ssh/wlr-fwd/identity-2.pub" >{seen}\n'
    )
    login_shell.chmod(0o755)
    subprocess.run(  # noqa: S603
        ["bash", "-c", remote_command],  # noqa: S607
        env={
            **os.environ,
            "HOME": str(remote_home),
            "SHELL": str(login_shell),
            "WLR_FWD_DIR": str(tmp_path / "remote-state"),
            "WLR_FWD_MACHINE": "example",
            "SSH_TTY": TTY,
            "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22",
            "SSH_AUTH_SOCK": str(sockets.make("forwarded")),
        },
        check=True,
        capture_output=True,
    )
    assert seen.read_text() == "".join(f"{public}\n" for public in publics)


def ssh_stub(tmp_path: Path) -> tuple[dict[str, str], Path]:
    """An ssh that records its arguments, for sshx."""
    tools = tmp_path / "tools"
    tools.mkdir()
    sent = tmp_path / "sent"
    stub = tools / "ssh"
    stub.write_text(
        f'#!/bin/sh\n[ "$1" = -G ] && exit 0\nprintf "%s\\0" "$@" >{sent}\n'
    )
    stub.chmod(0o755)
    return {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}, sent


def test_sshx_wraps_a_remote_command(
    env: dict[str, str], sockets: Sockets, tmp_path: Path
) -> None:
    environment, sent = ssh_stub(tmp_path)
    remote_state = tmp_path / "remote-state"
    seen = tmp_path / "seen"
    # The form of hyperspace attach. The command ends with exec and a comment, which must not
    # skip the cleanup.
    command = f'exec sh -c \'cat "$WLR_FWD_DIR/selected" >{seen}; exit 7\' # done'
    run_sshx(
        ["-t", "-o", "ConnectTimeout=10", "-p", "2222", "--", "example", command],
        environment,
    )
    args = sent.read_text().split("\0")[:-1]
    split = args.index("--")
    assert args[:6] == ["-t", "-o", "ConnectTimeout=10", "-p", "2222", "-o"]
    assert args[6].startswith("ForwardAgent=")
    assert args[split + 1 : split + 4] == ["example", "sh", "-c"]

    remote_home = tmp_path / "remote-home"
    remote_home.mkdir()
    (remote_home / ".wlrenv").symlink_to(REPO)
    agent = sockets.make("forwarded")
    result = subprocess.run(  # noqa: S603
        ["bash", "-c", " ".join(args[split + 2 :])],  # noqa: S607
        env={
            **os.environ,
            "HOME": str(remote_home),
            "WLR_FWD_DIR": str(remote_state),
            "WLR_FWD_MACHINE": "example",
            "SSH_TTY": TTY,
            "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22",
            "SSH_AUTH_SOCK": str(agent),
        },
        capture_output=True,
    )
    assert result.returncode == 7
    assert seen.read_text().split()[1] == "remote"
    assert (remote_state / "selected").read_text().split()[1] == "local"
    assert list((remote_state / "sessions").iterdir()) == []


def test_sshx_selects_the_pass_fwd_forward(
    env: dict[str, str], sockets: Sockets, tmp_path: Path
) -> None:
    environment, sent = ssh_stub(tmp_path)
    stub = Path(environment["PATH"].split(os.pathsep)[0]) / "ssh"
    stub.write_text(
        '#!/bin/sh\n[ "$1" = -G ] && { echo "hostname example"; exit 0; }\n'
        f'printf "%s\\0" "$@" >{sent}\n'
    )
    pass_fwd = stub.with_name("wlr-pass-fwd")
    pass_fwd.write_text(f"#!/bin/sh\necho {sockets.make('pass-fwd-example')}\n")
    pass_fwd.chmod(0o755)
    run_sshx(["example"], environment)
    args = sent.read_text().split("\0")[:-1]
    split = args.index("--")
    remote_sock = Path(args[args.index("-R") + 1].split(":")[0])

    remote_home = tmp_path / "remote-home"
    remote_home.mkdir()
    (remote_home / ".wlrenv").symlink_to(REPO)
    remote_state = tmp_path / "remote-state"
    seen = tmp_path / "seen"
    login_shell = tmp_path / "login-shell"
    login_shell.write_text(
        f'#!/bin/sh\nreadlink "$WLR_FWD_DIR/gpg-agent.sock" >{seen}\n'
    )
    login_shell.chmod(0o755)
    # ssh creates the forwarded socket on the remote before the command runs.
    forward = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    forward.bind(str(remote_sock))
    try:
        subprocess.run(  # noqa: S603
            ["bash", "-c", " ".join(args[split + 2 :])],  # noqa: S607
            env={
                **os.environ,
                "HOME": str(remote_home),
                "SHELL": str(login_shell),
                "WLR_FWD_DIR": str(remote_state),
                "WLR_FWD_MACHINE": "example",
                "SSH_TTY": TTY,
                "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22",
            },
            check=True,
            capture_output=True,
        )
    finally:
        forward.close()
        remote_sock.unlink(missing_ok=True)
    assert seen.read_text().strip() == str(remote_sock)


def test_sshx_options_after_host(env: dict[str, str], tmp_path: Path) -> None:
    environment, sent = ssh_stub(tmp_path)
    subprocess.run(  # noqa: S603
        [str(SSHX), "example", "-L", "1:localhost:2"],
        env=environment,
        check=True,
        capture_output=True,
    )
    args = sent.read_text().split("\0")[:-1]
    split = args.index("--")
    assert args[:2] == ["-L", "1:localhost:2"]
    assert "-t" in args[:split]
    assert args[split + 1 : split + 4] == ["example", "sh", "-c"]


def start_session(
    pid: int,
    agent: Path,
    tty: str = TTY,
    client: str = "1.2.3.4 1",
    origin: str | None = None,
) -> None:
    extra = {
        "SSH_CONNECTION": f"{client} 5.6.7.8 22",
        "SSH_AUTH_SOCK": str(agent),
        "SSH_TTY": tty,
    }
    if origin is not None:
        extra["WLR_FWD_ORIGIN"] = origin
    fwd("session-start", str(pid), extra=extra)


def selected(env: dict[str, str]) -> str:
    return (Path(env["WLR_FWD_DIR"]) / "selected").read_text().split()[0]


def test_session_input_selects_it_again(env: dict[str, str], sockets: Sockets) -> None:
    first_agent = sockets.make("first-agent")
    second_agent = sockets.make("second-agent")
    leader, follower = pty.openpty()
    tty = os.ttyname(follower)
    first = subprocess.Popen(["sleep", "60"])  # noqa: S607
    second = subprocess.Popen(["sleep", "60"])  # noqa: S607
    try:
        start_session(first.pid, first_agent, tty=tty)
        start_session(second.pid, second_agent, client="4.3.2.1 1")
        assert state(env, "ssh-agent.sock") == str(second_agent)
        # Input on a terminal sets its access time.
        future = time.time() + 30
        os.utime(tty, (future, os.stat(tty).st_mtime))
        wait_for(lambda: selected(env) == str(first.pid))
        assert state(env, "ssh-agent.sock") == str(first_agent)
    finally:
        for session in (first, second):
            session.kill()
            session.wait()
        os.close(leader)
        os.close(follower)


def local_terminal(
    follower: int, *command: str, extra: dict[str, str] | None = None
) -> subprocess.Popen[bytes]:
    return subprocess.Popen(  # noqa: S603
        [str(FWD), "local-terminal", *command],
        env={**os.environ, **(extra or {})},
        stdin=follower,
        stdout=follower,
        stderr=follower,
        start_new_session=True,
    )


def test_local_terminal_is_selected_on_input(
    env: dict[str, str], sockets: Sockets
) -> None:
    remote_agent = sockets.make("remote-agent")
    leader, follower = pty.openpty()
    tty = os.ttyname(follower)
    terminal = local_terminal(follower, "sleep", "60")
    remote = subprocess.Popen(["sleep", "60"])  # noqa: S607
    try:
        # The command runs in place of wlr-fwd, so the session is the command.
        wait_for(lambda: (Path(env["WLR_FWD_DIR"]) / "selected").exists())
        assert selected(env) == str(terminal.pid)
        assert state(env, "ssh-agent.sock") == env["WLR_FWD_LOCAL_SSH"]
        registration = Path(env["WLR_FWD_DIR"]) / f"sessions/{terminal.pid}.env"
        assert f"WLR_FWD_TTY={tty}\0" in registration.read_text()

        start_session(remote.pid, remote_agent)
        assert state(env, "ssh-agent.sock") == str(remote_agent)

        future = time.time() + 30
        os.utime(tty, (future, os.stat(tty).st_mtime))
        wait_for(lambda: selected(env) == str(terminal.pid))
        assert state(env, "ssh-agent.sock") == env["WLR_FWD_LOCAL_SSH"]
        assert fwd("kind", extra={"TMUX": "x"}) == "local"

        terminal.kill()
        terminal.wait()
        wait_for(lambda: not registration.exists())
    finally:
        for process in (terminal, remote):
            process.kill()
            process.wait()
        os.close(leader)
        os.close(follower)


@pytest.mark.parametrize(
    "extra",
    [{"TMUX": "x"}, {"SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22", "SSH_TTY": TTY}],
    ids=["tmux", "ssh"],
)
def test_local_terminal_in_tmux_or_ssh_only_runs_the_command(
    env: dict[str, str], extra: dict[str, str], tmp_path: Path
) -> None:
    leader, follower = pty.openpty()
    ran = tmp_path / "ran"
    try:
        terminal = local_terminal(follower, "touch", str(ran), extra=extra)
        assert terminal.wait(timeout=10) == 0
        assert ran.exists()
        assert not list((Path(env["WLR_FWD_DIR"]) / "sessions").glob("*"))
    finally:
        os.close(leader)
        os.close(follower)


def test_local_terminal_without_terminal_only_runs_the_command(
    env: dict[str, str], tmp_path: Path
) -> None:
    ran = tmp_path / "ran"
    subprocess.run(  # noqa: S603
        [str(FWD), "local-terminal", "touch", str(ran)],
        stdin=subprocess.DEVNULL,
        check=True,
        capture_output=True,
    )
    assert ran.exists()
    assert not (Path(env["WLR_FWD_DIR"]) / "selected").exists()


def test_session_end_prefers_a_session_from_the_same_address(
    env: dict[str, str], sockets: Sockets
) -> None:
    near_agent = sockets.make("near-agent")
    other_agent = sockets.make("other-agent")
    ending_agent = sockets.make("ending-agent")
    near = subprocess.Popen(["sleep", "60"])  # noqa: S607
    other = subprocess.Popen(["sleep", "60"])  # noqa: S607
    ending = subprocess.Popen(["sleep", "60"])  # noqa: S607
    try:
        start_session(near.pid, near_agent, client="1.2.3.4 1")
        start_session(other.pid, other_agent, client="4.3.2.1 1")
        start_session(ending.pid, ending_agent, client="1.2.3.4 2")
        # The session from the other address had more recent activity.
        later = time.time() + 30
        os.utime(Path(env["WLR_FWD_DIR"]) / f"sessions/{other.pid}.env", (later, later))
        assert state(env, "ssh-agent.sock") == str(ending_agent)

        fwd("session-end", str(ending.pid))
        assert selected(env) == str(near.pid)
        assert state(env, "ssh-agent.sock") == str(near_agent)
        assert (
            f"select {near.pid} remote (same address as {ending.pid} (1.2.3.4), "
            f"gone {ending.pid})" in Path(env["WLR_FWD_LOG"]).read_text()
        )

        # With no session from that address left, the most recent activity wins.
        fwd("session-end", str(near.pid))
        assert selected(env) == str(other.pid)
    finally:
        for session in (near, other, ending):
            session.kill()
            session.wait()


def test_watcher_drops_a_session_that_ends_without_cleanup(
    env: dict[str, str], sockets: Sockets
) -> None:
    agent = sockets.make("remote-agent")
    session = subprocess.Popen(["sleep", "60"])  # noqa: S607
    start_session(session.pid, agent)
    assert state(env, "ssh-agent.sock") == str(agent)
    session.kill()
    session.wait()
    wait_for(lambda: state(env, "ssh-agent.sock") == env["WLR_FWD_LOCAL_SSH"])
    assert list((Path(env["WLR_FWD_DIR"]) / "sessions").iterdir()) == []


def test_session_without_terminal_is_not_registered(
    env: dict[str, str], sockets: Sockets
) -> None:
    agent = sockets.make("remote-agent")
    session = subprocess.Popen(["sleep", "60"])  # noqa: S607
    try:
        fwd("select")
        # A command of a script or a job, for example ssh -o BatchMode=yes HOST COMMAND.
        fwd(
            "session-start",
            str(session.pid),
            extra={
                "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22",
                "SSH_AUTH_SOCK": str(agent),
            },
        )
        assert list((Path(env["WLR_FWD_DIR"]) / "sessions").iterdir()) == []
        assert state(env, "ssh-agent.sock") == env["WLR_FWD_LOCAL_SSH"]
        fwd("session-end", str(session.pid))
        assert state(env, "ssh-agent.sock") == env["WLR_FWD_LOCAL_SSH"]
        assert str(session.pid) not in Path(env["WLR_FWD_LOG"]).read_text()
    finally:
        session.kill()
        session.wait()


def test_sshx_without_terminal_does_not_select(
    env: dict[str, str], sockets: Sockets, tmp_path: Path
) -> None:
    environment, sent = ssh_stub(tmp_path)
    subprocess.run(  # noqa: S603
        [str(SSHX), "-o", "BatchMode=yes", "example", "true"],
        env=environment,
        stdin=subprocess.DEVNULL,
        check=True,
        capture_output=True,
    )
    args = sent.read_text().split("\0")[:-1]
    split = args.index("--")
    assert any(arg.startswith("ForwardAgent=") for arg in args[:split])
    remote_command = " ".join(args[split + 2 :])
    assert "session-start" not in remote_command

    remote_home = tmp_path / "remote-home"
    remote_home.mkdir()
    (remote_home / ".wlrenv").symlink_to(REPO)
    remote_state = tmp_path / "remote-state"
    subprocess.run(  # noqa: S603
        ["bash", "-c", remote_command],  # noqa: S607
        env={
            **os.environ,
            "HOME": str(remote_home),
            "WLR_FWD_DIR": str(remote_state),
            "WLR_FWD_MACHINE": "example",
            "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22",
            "SSH_AUTH_SOCK": str(sockets.make("forwarded")),
        },
        check=True,
        capture_output=True,
    )
    assert not (remote_state / "selected").exists()


def test_end_of_a_session_that_is_not_selected_keeps_the_selection(
    env: dict[str, str], sockets: Sockets
) -> None:
    idle_agent = sockets.make("idle-agent")
    poll_agent = sockets.make("poll-agent")
    here_agent = sockets.make("here-agent")
    idle = subprocess.Popen(["sleep", "60"])  # noqa: S607
    poll = subprocess.Popen(["sleep", "60"])  # noqa: S607
    here = subprocess.Popen(["sleep", "60"])  # noqa: S607
    try:
        # An old login from one machine, a short session from the same machine, and then the
        # session that the user types in.
        start_session(idle.pid, idle_agent, client="1.2.3.4 1")
        start_session(poll.pid, poll_agent, client="1.2.3.4 2")
        start_session(here.pid, here_agent, client="4.3.2.1 1")
        assert selected(env) == str(here.pid)

        fwd("session-end", str(poll.pid))
        assert selected(env) == str(here.pid)
        assert state(env, "ssh-agent.sock") == str(here_agent)
        assert not (Path(env["WLR_FWD_DIR"]) / f"sessions/{poll.pid}.env").exists()
        assert (
            f"remove {poll.pid} (not selected; {here.pid} stays)"
            in Path(env["WLR_FWD_LOG"]).read_text()
        )
    finally:
        for session in (idle, poll, here):
            session.kill()
            session.wait()


def test_agent_is_not_forwarded_back_to_its_machine(
    env: dict[str, str], sockets: Sockets
) -> None:
    agent = sockets.make("remote-agent")
    in_tmux = {"TMUX": "x"}
    none = str(Path(env["WLR_FWD_DIR"]) / "no-agent")
    session = subprocess.Popen(["sleep", "60"])  # noqa: S607
    try:
        fwd("select")
        back = fwd("forward-socket", "amygdalin.example.net", extra=in_tmux)
        other = fwd("forward-socket", "elsewhere", extra=in_tmux)
        assert os.readlink(back) == env["WLR_FWD_LOCAL_SSH_FWD"]
        assert fwd("origin", extra=in_tmux) == "here"

        start_session(session.pid, agent, origin="amygdalin")
        assert fwd("origin", extra=in_tmux) == "amygdalin"
        # A ControlMaster to the machine of the agent keeps its link, which now points at no
        # agent. Other hosts get the agent of the selection.
        assert os.readlink(back) == none
        assert os.readlink(other) == str(agent)
        result = subprocess.run(  # noqa: S603
            [str(FWD), "forward-socket", "amygdalin.example.net"],
            env={**os.environ, **in_tmux},
            capture_output=True,
            text=True,
        )
        assert result.returncode == 3
        assert result.stdout.strip() == back

        fwd("session-end", str(session.pid))
        assert os.readlink(back) == env["WLR_FWD_LOCAL_SSH_FWD"]
        assert os.readlink(other) == env["WLR_FWD_LOCAL_SSH_FWD"]
    finally:
        session.kill()
        session.wait()


def test_connection_back_from_a_remote_is_local(
    env: dict[str, str], sockets: Sockets
) -> None:
    agent = sockets.make("looped-agent")
    session = subprocess.Popen(["sleep", "60"])  # noqa: S607
    try:
        start_session(session.pid, agent, origin="here")
        assert selected(env) == str(session.pid)
        assert state(env, "ssh-agent.sock") == env["WLR_FWD_LOCAL_SSH"]
        assert fwd("kind", extra={"TMUX": "x"}) == "local"

        plain = {
            "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22",
            "SSH_AUTH_SOCK": str(agent),
            "WLR_FWD_ORIGIN": "HERE.example.net",
        }
        assert fwd("kind", extra=plain) == "local"
        assert fwd("forward-socket", extra=plain) == env["WLR_FWD_LOCAL_SSH_FWD"]
        result = subprocess.run(  # noqa: S603
            [str(FWD), "forward-socket", "here"],
            env={**os.environ, **plain},
            capture_output=True,
        )
        assert result.returncode == 3
    finally:
        session.kill()
        session.wait()


def test_sshx_does_not_forward_an_agent_back_to_its_machine(
    env: dict[str, str], sockets: Sockets, tmp_path: Path
) -> None:
    environment, sent = ssh_stub(tmp_path)
    tools = Path(environment["PATH"].split(os.pathsep)[0])
    (tools / "ssh").write_text(
        '#!/bin/sh\n[ "$1" = -G ] && { echo "hostname example"; exit 0; }\n'
        f'printf "%s\\0" "$@" >{sent}\n'
    )
    pass_fwd = tools / "wlr-pass-fwd"
    pass_fwd.write_text("#!/bin/sh\nexit 1\n")
    pass_fwd.chmod(0o755)
    agent = sockets.make("agent-of-example")
    session = subprocess.Popen(["sleep", "60"])  # noqa: S607
    try:
        # The user is at example and logged in here from there.
        start_session(session.pid, agent, origin="example")
        run_sshx(["example"], environment)
    finally:
        session.kill()
        session.wait()
    args = sent.read_text().split("\0")[:-1]
    split = args.index("--")
    forward = next(arg for arg in args[:split] if arg.startswith("ForwardAgent="))
    assert os.readlink(forward.removeprefix("ForwardAgent=")) == str(
        Path(env["WLR_FWD_DIR"]) / "no-agent"
    )
    remote_command = " ".join(args[split + 2 :])
    assert "WLR_FWD_ORIGIN" in remote_command
    assert "WLR_FWD_IDENTITIES" not in remote_command

    # On example, the session is the user at example, so it uses the agents of example.
    remote_home = tmp_path / "remote-home"
    remote_home.mkdir()
    (remote_home / ".wlrenv").symlink_to(REPO)
    remote_state = tmp_path / "remote-state"
    seen = tmp_path / "seen"
    login_shell = tmp_path / "login-shell"
    login_shell.write_text(
        f'#!/bin/sh\necho "$SSH_AUTH_SOCK" >{seen}\ncat "$WLR_FWD_DIR/selected" >>{seen}\n'
    )
    login_shell.chmod(0o755)
    subprocess.run(  # noqa: S603
        ["bash", "-c", remote_command],  # noqa: S607
        env={
            **os.environ,
            "HOME": str(remote_home),
            "SHELL": str(login_shell),
            "WLR_FWD_DIR": str(remote_state),
            "WLR_FWD_MACHINE": "example",
            "SSH_TTY": TTY,
            "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22",
            "SSH_AUTH_SOCK": str(sockets.make("forwarded")),
        },
        check=True,
        capture_output=True,
    )
    agent_line, selection = seen.read_text().splitlines()
    assert agent_line == env["WLR_FWD_LOCAL_SSH"]
    assert selection.split()[1] == "local"


def test_focus_is_held_while_a_session_is_selected(
    env: dict[str, str], sockets: Sockets
) -> None:
    agent = sockets.make("remote-agent")
    tmux = shutil.which("tmux")
    assert tmux is not None
    held = Path(env["WLR_FWD_DIR"]) / "held"
    subprocess.run(  # noqa: S603
        [tmux, "-f", str(TMUX_CONF), "new-session", "-d", "-s", "base"], check=True
    )
    leader, follower = pty.openpty()
    local = subprocess.Popen(  # noqa: S603
        [str(ATTACH), "-A", "-s", "base"],
        env={**os.environ, "TERM": "xterm-256color"},
        stdin=follower,
        stdout=follower,
        stderr=follower,
        start_new_session=True,
    )
    session = subprocess.Popen(["sleep", "60"])  # noqa: S607
    try:
        wait_for(lambda: (held.parent / "selected").exists())
        wait_for(lambda: selected(env) == str(local.pid))
        start_session(session.pid, agent)
        assert state(env, "ssh-agent.sock") == str(agent)

        # A focus event alone does not take the selection from the session.
        os.write(leader, b"\x1b[O\x1b[I")
        wait_for(lambda: (held / str(local.pid)).exists())
        assert state(env, "ssh-agent.sock") == str(agent)

        # A focus-out event after the hold also sets the activity time of the client, but the
        # client has no focus, so the hold stays.
        time.sleep(1.1)
        os.write(leader, b"\x1b[O")
        time.sleep(1)
        assert state(env, "ssh-agent.sock") == str(agent)

        # Input on the client after it gets focus again releases the hold.
        os.write(leader, b"\x1b[I")
        time.sleep(1.1)
        os.write(leader, b"x")
        wait_for(lambda: state(env, "ssh-agent.sock") == env["WLR_FWD_LOCAL_SSH"])
        log_file = Path(env["WLR_FWD_LOG"])
        selection = f"[release-held] select {local.pid} local (requested)"
        wait_for(lambda: selection in log_file.read_text())
        assert list(held.iterdir()) == []
        assert f"hold {local.pid} " in log_file.read_text()
    finally:
        session.kill()
        session.wait()
        local.terminate()
        local.wait()
        os.close(leader)
        os.close(follower)
        subprocess.run([tmux, "kill-server"], check=False)  # noqa: S603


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
            {
                "SSH_TTY": TTY,
                "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22",
                "SSH_AUTH_SOCK": str(agent),
            }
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


def test_refuses_state_directory_of_another_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir()
    link = tmp_path / "state"
    link.symlink_to(target)
    monkeypatch.setenv("WLR_FWD_DIR", str(link))
    monkeypatch.setenv("TMUX", "x")
    result = subprocess.run(  # noqa: S603
        [str(FWD), "kind"], capture_output=True, text=True
    )
    assert result.returncode == 1
    assert "not a directory that this user owns" in result.stderr


@pytest.fixture
def fake_systemctl(tmp_path: Path) -> dict[str, str]:
    """A systemctl whose service manager has SSH_ASKPASS, as environment.d sets it."""
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    systemctl = bin_dir / "systemctl"
    systemctl.write_text(
        "#!/bin/sh\n"
        '[ "$*" = "--user show-environment" ] || exit 1\n'
        "echo DISPLAY=:0\n"
        "echo SSH_ASKPASS=/nix/store/x-wlr-ssh-askpass\n"
    )
    systemctl.chmod(0o755)
    return {"PATH": f"{bin_dir}:{os.environ['PATH']}"}


def claude_env(env_file: Path, *names: str) -> list[str]:
    """Return the values of NAMES in a shell that sources ENV_FILE, as a Claude Code Bash command does."""
    script = f'. "{env_file}"; ' + "; ".join(
        f'printf "%s\\n" "${{{name}:-}}"' for name in names
    )
    return subprocess.run(  # noqa: S603
        ["bash", "--noprofile", "--norc", "-c", script],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()


def test_claude_session_start_points_a_background_session_at_the_selection(
    env: dict[str, str],
    sockets: Sockets,
    tmp_path: Path,
    fake_systemctl: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SSH_ASKPASS", raising=False)
    daemon_agent = sockets.make("daemon-agent")
    agent = sockets.make("remote-agent")
    env_file = tmp_path / "claude-env"
    session = subprocess.Popen(["sleep", "60"])  # noqa: S607
    try:
        fwd(
            "session-start",
            str(session.pid),
            extra={
                "SSH_TTY": TTY,
                "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22",
                "SSH_AUTH_SOCK": str(agent),
            },
        )
        # A background session keeps the agent of the shell that started the daemon, without
        # SSH_CONNECTION. Resume and compaction run the hook again.
        for _ in range(2):
            out = fwd(
                "claude-session-start",
                extra={
                    "CLAUDE_ENV_FILE": str(env_file),
                    "SSH_AUTH_SOCK": str(daemon_agent),
                    **fake_systemctl,
                },
            )
            assert out == ""
        link = Path(env["WLR_FWD_DIR"]) / "ssh-agent.sock"
        assert claude_env(
            env_file, "SSH_AUTH_SOCK", "SSH_SK_HELPER", "SSH_ASKPASS"
        ) == [
            str(link),
            str(SK_HELPER),
            "/nix/store/x-wlr-ssh-askpass",
        ]
        assert env_file.read_text().count("SSH_AUTH_SOCK") == 1
        assert os.readlink(link) == str(agent)
    finally:
        session.kill()
        session.wait()


def test_claude_session_start_keeps_a_set_askpass(
    env: dict[str, str], tmp_path: Path, fake_systemctl: dict[str, str]
) -> None:
    env_file = tmp_path / "claude-env"
    fwd(
        "claude-session-start",
        extra={
            "CLAUDE_ENV_FILE": str(env_file),
            "SSH_ASKPASS": "/usr/bin/own-askpass",
            **fake_systemctl,
        },
    )
    assert "SSH_ASKPASS" not in env_file.read_text()
    assert claude_env(env_file, "SSH_AUTH_SOCK") == [
        str(Path(env["WLR_FWD_DIR"]) / "ssh-agent.sock")
    ]
    assert state(env, "ssh-agent.sock") == env["WLR_FWD_LOCAL_SSH"]


def test_claude_session_start_leaves_a_plain_ssh_session_alone(
    env: dict[str, str], sockets: Sockets, tmp_path: Path
) -> None:
    env_file = tmp_path / "claude-env"
    fwd(
        "claude-session-start",
        extra={
            "CLAUDE_ENV_FILE": str(env_file),
            "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22",
            "SSH_AUTH_SOCK": str(sockets.make("connection-agent")),
        },
    )
    assert not env_file.exists()


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
