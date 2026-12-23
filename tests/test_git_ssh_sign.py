import fcntl
import importlib.machinery
import importlib.util
import io
import json
import os
import select
import shutil
import socket
import subprocess
import sys
import termios
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
from pytest_mock import MockerFixture

WRAPPER = Path(__file__).resolve().parents[1] / "lib/git-ssh-sign.py"
DISPATCHER = Path(__file__).resolve().parents[1] / "bin/git/wlr-git-ssh-sign"
FALLBACK = Path(__file__).resolve().parents[1] / "bin/git/wlr-git-ssh-verify"


def command(args: list[str], cwd: Path, data: bytes | None = None) -> bytes:
    return subprocess.run(  # noqa: S603
        args, cwd=cwd, input=data, check=True, capture_output=True
    ).stdout


@pytest.fixture(autouse=True)
def clean_confirmation_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for name in (
        "WAYLAND_DISPLAY",
        "SSH_CONNECTION",
        "SSH_CLIENT",
        "SSH_TTY",
        "CANCEL",
        "MUTATE",
        "TMUX",
    ):
        monkeypatch.delenv(name, raising=False)
    # Keep wlr-fwd and wlr-ssh-add away from the agents and links of this machine.
    monkeypatch.setenv("WLR_FWD_DIR", str(tmp_path / "wlr-fwd"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "runtime"))
    # The signer runs wlr-fwd ensure, which links ~/.ssh/wlr-fwd.
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture
def wrapper() -> ModuleType:
    loader = importlib.machinery.SourceFileLoader("git_ssh_sign", str(WRAPPER))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture
def signing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-test")
    command(["git", "init", "-b", "test-branch", str(tmp_path)], tmp_path)
    command(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", "key"], tmp_path)
    tools = tmp_path / "tools"
    tools.mkdir()
    prompt = tools / "wayprompt"
    prompt.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "pathlib.Path('prompt.json').write_text(json.dumps(sys.argv[1:]))\n"
        "if os.environ.get('MUTATE'):\n"
        "    pathlib.Path(os.environ['MUTATE']).write_bytes(b'changed after confirmation')\n"
        "sys.exit(int(os.environ.get('CANCEL', '0')))\n"
    )
    prompt.chmod(0o755)
    agent = tools / "ssh-add"
    agent.write_text(f"#!{sys.executable}\nimport sys\nsys.exit(1)\n")
    agent.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    return tmp_path


def sign(
    repo: Path, args: list[str], data: bytes | None = None
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603
        [sys.executable, str(WRAPPER), *args],
        cwd=repo,
        input=data,
        capture_output=True,
    )


def verify(repo: Path, payload: bytes, signature: bytes) -> None:
    (repo / "signature").write_bytes(signature)
    command(
        ["ssh-keygen", "-Y", "check-novalidate", "-n", "git", "-s", "signature"],
        repo,
        payload,
    )


def commit_payload(repo: Path, parent: str = "") -> bytes:
    (repo / "included.txt").write_text("signed tree\n")
    command(["git", "add", "included.txt"], repo)
    tree = command(["git", "write-tree"], repo).decode().strip()
    (repo / "unrelated.txt").write_text("not in signed tree\n")
    command(["git", "add", "unrelated.txt"], repo)
    parents = f"parent {parent}\n" if parent else ""
    return (
        f"tree {tree}\n{parents}author Actual Author <author@example.com> 123 +0000\n"
        "committer Other Person <other@example.com> 124 +0000\n\n"
        "Actual subject\n\nBody with trailing whitespace  \n\n"
    ).encode()


@pytest.mark.parametrize("mode", ["file", "stdin", "implicit"])
def test_exact_payload_and_commit_context(
    signing: Path, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = commit_payload(signing)
    args = ["-Y", "sign", "-n", "git", "-f", "key"]
    if mode == "file":
        (signing / "payload").write_bytes(payload)
        monkeypatch.setenv("MUTATE", "payload")
        args.append("payload")
    elif mode == "stdin":
        args.append("-")
    result = sign(signing, args, payload if mode != "file" else None)
    assert result.returncode == 0, result.stderr
    signature = (
        (signing / "payload.sig").read_bytes() if mode == "file" else result.stdout
    )
    verify(signing, payload, signature)
    prompt = json.loads((signing / "prompt.json").read_text())
    text = prompt[prompt.index("--description") + 1]
    assert "Actual Author <author@example.com>" in text
    assert "Actual subject\n\nBody with trailing whitespace  \n\n" in text
    assert "Branch: test-branch" in text
    assert f"Working directory: {signing}" in text
    assert f"Repository: {signing}" in text
    assert "included.txt" in text
    assert "unrelated.txt" not in text
    assert "--get-pin" not in prompt
    assert prompt[-4:] == ["--button-ok", "Sign", "--button-cancel", "Cancel"]


@pytest.mark.parametrize("status", ["10", "20"])
def test_cancel_never_signs(
    signing: Path, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    monkeypatch.setenv("CANCEL", status)
    result = sign(signing, ["-Y", "sign", "-n", "git", "-f", "missing-key"], b"payload")
    assert result.returncode != 0
    assert not result.stdout
    assert not result.stderr


def test_tag_and_non_utf8_bytes(signing: Path) -> None:
    payload = (
        b"object "
        + b"a" * 40
        + b"\ntype commit\ntag v1\ntagger Tag Author <tag@example.com> 123 +0000\n\nRelease\n\xff\x00\n"
    )
    result = sign(signing, ["-Ysign", "-ngit", "-fkey", "-"], payload)
    assert result.returncode == 0, result.stderr
    verify(signing, payload, result.stdout)
    prompt = json.loads((signing / "prompt.json").read_text())
    text = prompt[prompt.index("--description") + 1]
    assert "Tag: v1" in text
    assert "Tagger: Tag Author" in text
    assert "Target: commit " + "a" * 40 in text
    assert "Release" in text
    assert "Changes" not in text


def test_verification_does_not_prompt(signing: Path) -> None:
    result = sign(
        signing, ["-Y", "check-novalidate", "-n", "git", "-s", "missing"], b"payload"
    )
    assert result.returncode != 0
    assert not (signing / "prompt.json").exists()


def test_git_commit_and_tag_invocations(signing: Path) -> None:
    commit_payload(signing)
    config = [
        "git",
        "-c",
        "user.name=Test Author",
        "-c",
        "user.email=test@example.com",
        "-c",
        "gpg.format=ssh",
        "-c",
        f"gpg.ssh.program={DISPATCHER}",
        "-c",
        f"user.signingkey={signing / 'key'}",
    ]
    command([*config, "commit", "-S", "-m", "Git commit message"], signing)
    prompt = json.loads((signing / "prompt.json").read_text())
    assert "Git commit message" in prompt[prompt.index("--description") + 1]
    command([*config, "tag", "-s", "v1", "-m", "Git tag message"], signing)
    prompt = json.loads((signing / "prompt.json").read_text())
    text = prompt[prompt.index("--description") + 1]
    assert "Tag: v1" in text
    assert "Git tag message" in text
    assert b"BEGIN SSH SIGNATURE" in command(["git", "cat-file", "tag", "v1"], signing)


@pytest.mark.parametrize(
    "program", [DISPATCHER, FALLBACK], ids=["dispatcher", "fallback"]
)
def test_git_log_verifies_through_dispatcher(signing: Path, program: Path) -> None:
    commit_payload(signing)
    public = (signing / "key.pub").read_text()
    (signing / "allowed").write_text(f"test@example.com {public}")
    config = [
        "git",
        "-c",
        "user.name=Test Author",
        "-c",
        "user.email=test@example.com",
        "-c",
        "gpg.format=ssh",
        "-c",
        f"gpg.ssh.program={program}",
        "-c",
        f"gpg.ssh.allowedSignersFile={signing / 'allowed'}",
        "-c",
        f"user.signingkey={signing / 'key'}",
    ]
    command([*config, "commit", "-S", "-m", "Signed"], signing)
    (signing / "prompt.json").unlink()
    status = command([*config, "log", "-1", "--format=%G? %GS"], signing)
    assert status == b"G test@example.com\n"
    assert not (signing / "prompt.json").exists()


@pytest.mark.parametrize(
    "args",
    [
        ["-Y", "sign", "-n", "git", "-f", "key", "-"],
        ["-Ysign", "-n", "git", "-f", "key", "-"],
        ["-n", "git", "-Y", "sign", "-f", "key", "-"],
        ["-Y", "check-novalidate", "-n", "git", "-Y", "sign", "-f", "key", "-"],
        ["-Y", "verify", "-n", "git", "-Ysign", "-f", "key", "-"],
    ],
)
def test_dispatcher_confirms_possible_signing(
    signing: Path, monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    monkeypatch.setenv("CANCEL", "10")
    result = subprocess.run(  # noqa: S603
        [str(DISPATCHER), *args], cwd=signing, input=b"payload", capture_output=True
    )
    assert result.returncode != 0
    assert not result.stdout
    assert (signing / "prompt.json").exists()


def test_multiple_files_and_existing_signature(signing: Path) -> None:
    for name in ["first", "second"]:
        (signing / name).write_bytes(name.encode())
    args = ["-Y", "sign", "-n", "git", "-f", "key", "first", "second"]
    result = sign(signing, args)
    assert result.returncode == 0, result.stderr
    for name in ["first", "second"]:
        verify(signing, name.encode(), (signing / f"{name}.sig").read_bytes())
    previous = (signing / "first.sig").read_bytes()
    (signing / "first").write_bytes(b"changed")
    sign(signing, args, b"n\nn\n")
    assert (signing / "first.sig").read_bytes() == previous


@pytest.mark.parametrize("platform", ["linux", "darwin"])
@pytest.mark.parametrize("ssh_variable", ["SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"])
def test_ssh_bypasses_inherited_gui(
    wrapper: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    platform: str,
    ssh_variable: str,
) -> None:
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setenv("WAYLAND_DISPLAY", "inherited-wayland")
    monkeypatch.setenv(ssh_variable, "remote-session")
    kind = wrapper.selection_kind()
    assert kind == "remote"
    gui = mocker.patch.object(wrapper, "gui_confirmation")
    run = mocker.patch.object(wrapper.subprocess, "run")
    mocker.patch.object(wrapper, "terminal_owner", return_value="user")
    terminal = mocker.patch.object(wrapper, "terminal_confirmation", return_value=True)
    assert wrapper.confirm("payload", kind) is True
    terminal.assert_called_once_with("payload")
    gui.assert_not_called()
    run.assert_not_called()


@pytest.mark.parametrize("approved", [True, False])
def test_no_display_uses_terminal(
    wrapper: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    approved: bool,
) -> None:
    mocker.patch.object(wrapper, "terminal_owner", return_value="user")
    monkeypatch.setattr(sys, "platform", "linux")
    gui = mocker.patch.object(wrapper, "gui_confirmation")
    terminal = mocker.patch.object(
        wrapper, "terminal_confirmation", return_value=approved
    )
    assert wrapper.confirm("payload", "local") is approved
    terminal.assert_called_once_with("payload")
    gui.assert_not_called()


@pytest.mark.parametrize("status, approved", [(0, True), (10, False), (20, False)])
def test_wayland_result_does_not_fall_back(
    wrapper: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    status: int,
    approved: bool,
) -> None:
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-test")
    monkeypatch.setattr(sys, "platform", "darwin")
    run = mocker.patch.object(
        wrapper.subprocess,
        "run",
        return_value=subprocess.CompletedProcess([], status, b"", b""),
    )
    terminal = mocker.patch.object(wrapper, "terminal_confirmation")
    assert wrapper.confirm("payload", "local") is approved
    assert run.call_count == 1
    assert run.call_args.args[0] == [
        "wayprompt",
        "--title",
        "Confirm Git signature",
        "--description",
        "payload",
        "--button-ok",
        "Sign",
        "--button-cancel",
        "Cancel",
    ]
    terminal.assert_not_called()


@pytest.mark.parametrize(
    "failure", [FileNotFoundError("missing"), PermissionError("denied"), 1, 2, -15]
)
@pytest.mark.parametrize("approved", [True, False])
def test_wayland_failure_falls_back(
    wrapper: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    failure: OSError | int,
    approved: bool,
) -> None:
    mocker.patch.object(wrapper, "terminal_owner", return_value="user")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-test")
    run = mocker.patch.object(wrapper.subprocess, "run")
    if isinstance(failure, OSError):
        run.side_effect = failure
    else:
        run.return_value = subprocess.CompletedProcess(
            [], failure, b"", b"backend error"
        )
    terminal = mocker.patch.object(
        wrapper, "terminal_confirmation", return_value=approved
    )
    assert wrapper.confirm("payload", "local") is approved
    terminal.assert_called_once_with("payload")
    assert "wayprompt" in capsys.readouterr().err


@pytest.mark.parametrize(
    "answer, approved",
    [(b"sign\n", True), (b"cancel\n", False), (b"", False), (b"unexpected\n", False)],
)
def test_macos_confirmation_passes_text_as_data(
    wrapper: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    answer: bytes,
    approved: bool,
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    text = 'message "quoted" \\ text\non run\ndo shell script "touch /tmp/unwanted"\nend run'
    run = mocker.patch.object(
        wrapper.subprocess,
        "run",
        return_value=subprocess.CompletedProcess([], 0, answer, b""),
    )
    terminal = mocker.patch.object(wrapper, "terminal_confirmation")
    assert wrapper.confirm(text, "local") is approved
    args = run.call_args.args[0]
    assert args[:2] == ["osascript", "-e"]
    assert len(args) == 4
    assert args[3] == text
    assert text not in args[2]
    assert "item 1 of argv" in args[2]
    assert 'default button "Sign"' in args[2]
    assert "on error number -128" in args[2]
    assert run.call_args.kwargs == {
        "check": False,
        "stdin": subprocess.DEVNULL,
        "capture_output": True,
    }
    terminal.assert_not_called()


@pytest.mark.parametrize(
    "failure", [FileNotFoundError("missing"), PermissionError("denied"), 1, -15]
)
def test_macos_failure_falls_back(
    wrapper: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    failure: OSError | int,
) -> None:
    mocker.patch.object(wrapper, "terminal_owner", return_value="user")
    monkeypatch.setattr(sys, "platform", "darwin")
    run = mocker.patch.object(wrapper.subprocess, "run")
    if isinstance(failure, OSError):
        run.side_effect = failure
    else:
        run.return_value = subprocess.CompletedProcess(
            [], failure, b"", b"backend error"
        )
    terminal = mocker.patch.object(wrapper, "terminal_confirmation", return_value=True)
    assert wrapper.confirm("payload", "local") is True
    terminal.assert_called_once_with("payload")
    assert "osascript" in capsys.readouterr().err


def test_macos_after_wayland_failure(
    wrapper: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-test")
    run = mocker.patch.object(
        wrapper.subprocess,
        "run",
        side_effect=[
            FileNotFoundError("wayprompt missing"),
            subprocess.CompletedProcess([], 0, b"sign\n", b""),
        ],
    )
    terminal = mocker.patch.object(wrapper, "terminal_confirmation")
    assert wrapper.confirm("payload", "local") is True
    assert [call.args[0][0] for call in run.call_args_list] == [
        "wayprompt",
        "osascript",
    ]
    terminal.assert_not_called()


@pytest.mark.parametrize(
    "answers, approved",
    [
        (["Sign\n"], True),
        (["Cancel\n"], False),
        (["cancel\n"], False),
        ([""], False),
        (["\n", "yes\n", "sign\n", "SIGN\n", "Sign\n"], True),
    ],
)
def test_terminal_requires_explicit_approval(
    wrapper: ModuleType,
    mocker: MockerFixture,
    answers: list[str],
    approved: bool,
) -> None:
    tty = mocker.MagicMock(spec=io.TextIOWrapper)
    tty.__enter__.return_value = tty
    tty.isatty.return_value = True
    tty.readline.side_effect = answers
    opened = mocker.patch("builtins.open", return_value=tty)
    assert wrapper.terminal_confirmation("exact description\n") is approved
    assert opened.call_args_list == [
        mocker.call("/dev/tty", encoding="utf-8"),
        mocker.call("/dev/tty", "w", encoding="utf-8"),
    ]
    assert tty.readline.call_count == len(answers)
    assert tty.flush.call_count == len(answers)
    assert tty.write.call_args_list[0].args == (
        "Confirm Git signature\n\nexact description\n\n\n",
    )
    assert tty.__exit__.call_count == 2


@pytest.mark.parametrize("failure", ["open", "not-tty", "read", "write"])
def test_terminal_unavailable_refuses(
    wrapper: ModuleType,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    failure: str,
) -> None:
    tty = mocker.MagicMock(spec=io.TextIOWrapper)
    tty.__enter__.return_value = tty
    tty.isatty.return_value = failure != "not-tty"
    opened = mocker.patch("builtins.open", return_value=tty)
    if failure == "open":
        opened.side_effect = OSError("no controlling terminal")
    elif failure == "read":
        tty.readline.side_effect = OSError("terminal disconnected")
    elif failure == "write":
        tty.write.side_effect = OSError("terminal disconnected")
    assert wrapper.terminal_confirmation("payload") is False
    assert "refusing to sign" in capsys.readouterr().err


@pytest.mark.parametrize("approved", [True, False])
def test_terminal_main_preserves_stdin_payload(
    wrapper: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    approved: bool,
) -> None:
    mocker.patch.object(wrapper, "terminal_owner", return_value="user")
    payload = b"arbitrary\xff\x00\r\nSign\n\ntrailing spaces  \n\n"
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "argv", [str(WRAPPER), "-Y", "sign", "-n", "git", "-"])
    stdin = io.TextIOWrapper(io.BytesIO(payload))
    monkeypatch.setattr(sys, "stdin", stdin)
    mocker.patch.object(wrapper, "description", return_value="payload description")
    mocker.patch.object(wrapper, "selection_kind", return_value="local")
    tty = mocker.MagicMock(spec=io.TextIOWrapper)
    tty.__enter__.return_value = tty
    tty.isatty.return_value = True
    tty.readline.return_value = "Sign\n" if approved else "Cancel\n"
    mocker.patch("builtins.open", return_value=tty)
    run = mocker.patch.object(
        wrapper.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)
    )
    assert wrapper.main() == (0 if approved else 1)
    if approved:
        run.assert_called_once_with(
            ["ssh-keygen", "-Y", "sign", "-n", "git", "-"],
            input=payload,
            env=None,
            check=False,
        )
    else:
        run.assert_not_called()


def test_remote_without_terminal_relies_on_agent(
    wrapper: ModuleType,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mocker.patch.object(wrapper, "terminal_owner", return_value="none")
    gui = mocker.patch.object(wrapper, "gui_confirmation")
    terminal = mocker.patch.object(wrapper, "terminal_confirmation")
    assert wrapper.confirm("payload", "remote") is True
    gui.assert_not_called()
    terminal.assert_not_called()
    assert "agent of that machine asks" in capsys.readouterr().err


def test_none_without_terminal_refuses(
    wrapper: ModuleType, mocker: MockerFixture
) -> None:
    mocker.patch.object(wrapper, "terminal_owner", return_value="none")
    gui = mocker.patch.object(wrapper, "gui_confirmation")
    terminal = mocker.patch.object(wrapper, "terminal_confirmation", return_value=False)
    assert wrapper.confirm("payload", "none") is False
    gui.assert_not_called()
    terminal.assert_called_once_with("payload")


def test_selection_kind_reads_wlr_fwd(
    wrapper: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert wrapper.selection_kind() == "local"
    (tmp_path / "wlr-fwd").mkdir()
    (tmp_path / "wlr-fwd" / "kind").write_text("remote\n")
    monkeypatch.setenv("TMUX", "tmux-test,1,0")
    assert wrapper.selection_kind() == "remote"


def test_remote_hardware_key_missing_from_agent_refuses(
    wrapper: ModuleType,
    mocker: MockerFixture,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mocker.patch.object(wrapper, "stale_agent_link", return_value=None)
    public = tmp_path / "id_ed25519_sk.pub"
    public.write_text("sk-ssh-ed25519@openssh.com AAAA test\n")
    listing = b"256 SHA256:test test (ED25519-SK)\n"
    mocker.patch.object(
        wrapper,
        "capture",
        side_effect=[
            subprocess.CompletedProcess([], 0, listing),
            subprocess.CompletedProcess([], 1, b""),
        ],
    )
    run = mocker.patch.object(wrapper.subprocess, "run")
    assert wrapper.load_key(str(public), "remote") is False
    run.assert_not_called()
    assert "run wlr-ssh-add" in capsys.readouterr().err


def test_remote_disk_key_missing_from_agent_signs_here(
    wrapper: ModuleType, mocker: MockerFixture, tmp_path: Path
) -> None:
    mocker.patch.object(wrapper, "stale_agent_link", return_value=None)
    public = tmp_path / "id_ed25519.pub"
    public.write_text("ssh-ed25519 AAAA test\n")
    (tmp_path / "id_ed25519").write_text("private\n")
    listing = b"256 SHA256:test test (ED25519)\n"
    mocker.patch.object(
        wrapper,
        "capture",
        side_effect=[
            subprocess.CompletedProcess([], 0, listing),
            subprocess.CompletedProcess([], 1, b""),
        ],
    )
    run = mocker.patch.object(wrapper.subprocess, "run")
    assert wrapper.load_key(str(public), "remote") is True
    run.assert_not_called()


def test_remote_agent_only_key_missing_from_agent_refuses(
    wrapper: ModuleType,
    mocker: MockerFixture,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mocker.patch.object(wrapper, "stale_agent_link", return_value=None)
    # An identity slot of a remote client has only the public key, for any key type.
    public = tmp_path / "identity-1.pub"
    public.write_text("ecdsa-sha2-nistp256 AAAA test\n")
    listing = b"256 SHA256:test test (ECDSA)\n"
    mocker.patch.object(
        wrapper,
        "capture",
        side_effect=[
            subprocess.CompletedProcess([], 0, listing),
            subprocess.CompletedProcess([], 1, b""),
        ],
    )
    run = mocker.patch.object(wrapper.subprocess, "run")
    assert wrapper.load_key(str(public), "remote") is False
    run.assert_not_called()
    assert "run wlr-ssh-add" in capsys.readouterr().err


def test_terminal_owner_classifies_terminals(
    wrapper: ModuleType,
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    pane_master, pane = os.openpty()
    hidden_master, hidden = os.openpty()
    try:
        pane_tty, hidden_tty = os.ttyname(pane), os.ttyname(hidden)
        controlling = mocker.patch.object(wrapper, "controlling_terminal")

        controlling.return_value = None
        assert wrapper.terminal_owner() == "none"

        controlling.return_value = hidden_tty
        assert wrapper.terminal_owner() == "other"
        for console in ("/dev/tty2", "/dev/console"):
            controlling.return_value = console
            assert wrapper.terminal_owner() == "user"

        # The terminal of an ssh session or a local-terminal session.
        controlling.return_value = pane_tty
        for name in ("SSH_TTY", "WLR_FWD_TTY"):
            monkeypatch.setenv(name, pane_tty)
            assert wrapper.terminal_owner() == "user"
            monkeypatch.delenv(name)
        assert wrapper.terminal_owner() == "other"

        # A pane of the tmux server in TMUX.
        tools = tmp_path / "tools"
        tools.mkdir()
        (tools / "tmux").write_text(
            "#!/bin/sh\n"
            f'[ "$*" = "-S {tmp_path}/socket list-panes -a -F #{{pane_tty}}" ] || exit 1\n'
            f"echo /dev/pts/nonexistent; echo {pane_tty}\n"
        )
        (tools / "tmux").chmod(0o755)
        monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv("TMUX", f"{tmp_path}/socket,1,0")
        assert wrapper.terminal_owner() == "user"
        # A harness in that pane runs commands on terminals of its own.
        controlling.return_value = hidden_tty
        monkeypatch.setenv("SSH_TTY", pane_tty)
        assert wrapper.terminal_owner() == "other"
    finally:
        for fd in (pane_master, pane, hidden_master, hidden):
            os.close(fd)


def test_remote_on_hidden_terminal_relies_on_agent(
    wrapper: ModuleType,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mocker.patch.object(wrapper, "terminal_owner", return_value="other")
    gui = mocker.patch.object(wrapper, "gui_confirmation")
    terminal = mocker.patch.object(wrapper, "terminal_confirmation")
    assert wrapper.confirm("commit details", "remote") is True
    gui.assert_not_called()
    terminal.assert_not_called()
    err = capsys.readouterr().err
    assert "no terminal that the user sees" in err
    assert "commit details" in err


@pytest.mark.parametrize("kind", ["local", "none"])
def test_no_gui_on_hidden_terminal_refuses(
    wrapper: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    kind: str,
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    mocker.patch.object(wrapper, "terminal_owner", return_value="other")
    terminal = mocker.patch.object(wrapper, "terminal_confirmation")
    assert wrapper.confirm("payload", kind) is False
    terminal.assert_not_called()
    assert "refusing to sign" in capsys.readouterr().err


def sign_on_terminal(
    repo: Path, args: list[str], tty_name_variable: str | None
) -> tuple[subprocess.Popen[bytes], int, int]:
    """Start the signer with a new pseudo-terminal as its controlling terminal.

    The caller closes both ends. A read of the master end fails while no process has the other
    end open, so this process keeps it open.
    """
    master, slave = os.openpty()
    env = dict(os.environ)
    if tty_name_variable:
        env[tty_name_variable] = os.ttyname(slave)

    def take_terminal() -> None:
        os.setsid()
        fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

    process = subprocess.Popen(  # noqa: S603
        [sys.executable, str(WRAPPER), *args],
        cwd=repo,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        preexec_fn=take_terminal,
    )
    return process, master, slave


def read_until(master: int, marker: bytes, timeout: float = 20) -> bytes:
    output = b""
    deadline = time.monotonic() + timeout
    while marker not in output:
        remaining = deadline - time.monotonic()
        assert remaining > 0, output
        ready, _, _ = select.select([master], [], [], remaining)
        if ready:
            output += os.read(master, 4096)
    return output


@pytest.fixture
def agent(signing: Path, tmp_path: Path) -> Iterator[Path]:
    """Start an empty ssh-agent behind the wlr-fwd links, and use the real ssh-add."""
    (signing / "tools" / "ssh-add").unlink()
    socket = tmp_path / "agent.sock"
    # The signer accepts only an agent that sshd serves, and the kernel names a process after
    # the file that it runs.
    renamed = tmp_path / "bin" / "sshd-session"
    renamed.parent.mkdir()
    agent_program = shutil.which("ssh-agent")
    assert agent_program
    renamed.symlink_to(agent_program)
    process = subprocess.Popen(  # noqa: S603
        [str(renamed), "-D", "-a", str(socket)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 10
        while not socket.exists():
            assert time.monotonic() < deadline
            time.sleep(0.05)
        links = tmp_path / "wlr-fwd"
        links.mkdir(exist_ok=True)
        # With all three links, wlr-fwd ensure does not select again.
        for name in ("ssh-agent.sock", "ssh-agent-fwd.sock", "gpg-agent.sock"):
            (links / name).symlink_to(socket)
        yield links / "ssh-agent.sock"
    finally:
        process.kill()
        process.wait()


@pytest.mark.skipif(sys.platform != "linux", reason="needs Linux pseudo-terminals")
@pytest.mark.parametrize(
    "case", ["visible", "hidden-agent", "hidden-key-file", "hidden-private-key"]
)
def test_remote_signing_on_terminal(
    signing: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    case: str,
) -> None:
    if case == "visible":
        (tmp_path / "wlr-fwd").mkdir()
        monkeypatch.setenv("SSH_AUTH_SOCK", str(tmp_path / "wlr-fwd/ssh-agent.sock"))
    else:
        link = request.getfixturevalue("agent")
        monkeypatch.setenv("SSH_AUTH_SOCK", str(link))
        if case == "hidden-private-key":
            # -f names the private key, and no public key file is beside it.
            (signing / "key.pub").unlink()
        if case == "hidden-agent":
            subprocess.run(  # noqa: S603
                ["ssh-add", "-q", str(signing / "key")],  # noqa: S607
                check=True,
                capture_output=True,
            )
    (tmp_path / "wlr-fwd" / "kind").write_text("remote\n")
    payload = commit_payload(signing)
    (signing / "payload").write_bytes(payload)
    args = ["-Y", "sign", "-n", "git", "-f", "key", "payload"]
    visible = case == "visible"
    process, master, slave = sign_on_terminal(
        signing, args, "SSH_TTY" if visible else None
    )
    try:
        if visible:
            # The user's own terminal still gets the prompt with the commit details.
            prompt = read_until(master, b"Type Sign to sign")
            assert b"Actual subject" in prompt
            os.write(master, b"Sign\n")
        _, err = process.communicate(timeout=30)
    finally:
        process.kill()
        os.close(master)
        os.close(slave)
    assert not (signing / "prompt.json").exists()
    assert (b"no terminal that the user sees" in err) is not visible
    if case.startswith("hidden-") and case != "hidden-agent":
        # Without a confirmation here, a key file must not sign in place of the agent.
        assert process.returncode == 1, err
        assert (
            b"forwarded agent does not have this key"
            if case == "hidden-key-file"
            else b"is a private key"
        ) in err
        assert not (signing / "payload.sig").exists()
    else:
        assert process.returncode == 0, err
        verify(signing, payload, (signing / "payload.sig").read_bytes())


def test_stale_agent_link(
    wrapper: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    link = str(tmp_path / "wlr-fwd" / "ssh-agent.sock")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/run/user/1000/ssh-agent")
    assert wrapper.stale_agent_link() == link
    monkeypatch.delenv("SSH_AUTH_SOCK")
    assert wrapper.stale_agent_link() == link
    monkeypatch.setenv("SSH_AUTH_SOCK", link)
    assert wrapper.stale_agent_link() is None
    # A plain ssh shell uses the agent of its own connection.
    monkeypatch.setenv("SSH_AUTH_SOCK", str(tmp_path / "forwarded-agent"))
    monkeypatch.setenv("SSH_CONNECTION", "192.0.2.1 1 192.0.2.2 22")
    assert wrapper.stale_agent_link() is None
    monkeypatch.setenv("TMUX", "tmux-test,1,0")
    assert wrapper.stale_agent_link() == link


def test_remote_stale_agent_names_the_link(
    wrapper: ModuleType,
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    public = tmp_path / "identity-1.pub"
    public.write_text("ecdsa-sha2-nistp256 AAAA test\n")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/run/user/1000/ssh-agent")
    mocker.patch.object(
        wrapper, "stale_agent_link", return_value="/run/wlr-fwd/ssh-agent.sock"
    )
    mocker.patch.object(
        wrapper,
        "capture",
        side_effect=[
            subprocess.CompletedProcess([], 0, b"256 SHA256:test test (ECDSA)\n"),
            subprocess.CompletedProcess([], 1, b""),
        ],
    )
    assert wrapper.load_key(str(public), "remote") is False
    err = capsys.readouterr().err
    assert "SSH_AUTH_SOCK is /run/user/1000/ssh-agent" in err
    assert "SSH_AUTH_SOCK=/run/wlr-fwd/ssh-agent.sock" in err


@pytest.mark.parametrize("case", ["in-agent", "key-file", "missing", "unreadable"])
def test_delegated_signing_needs_the_forwarding_agent(
    wrapper: ModuleType,
    mocker: MockerFixture,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    case: str,
) -> None:
    public = tmp_path / "id_ed25519.pub"
    if case != "missing":
        public.write_text("ssh-ed25519 AAAA test\n")
    # A key file that could sign without the agent.
    (tmp_path / "id_ed25519").write_text("private\n")
    listing = b"256 SHA256:test test (ED25519)\n"
    capture = mocker.patch.object(
        wrapper,
        "capture",
        side_effect=[
            subprocess.CompletedProcess([], 1 if case == "unreadable" else 0, listing),
            subprocess.CompletedProcess([], 0 if case == "in-agent" else 1, listing),
        ],
    )
    run = mocker.patch.object(wrapper.subprocess, "run")
    agent = str(tmp_path / "forwarded.sock")
    assert wrapper.load_key(str(public), "remote", agent) is (case == "in-agent")
    run.assert_not_called()
    if case == "missing":
        capture.assert_not_called()
    if case in {"in-agent", "key-file"}:
        # ssh-add asks the agent that delegated_agent() checked, not SSH_AUTH_SOCK.
        assert capture.call_args.args[1]["SSH_AUTH_SOCK"] == agent
    err = capsys.readouterr().err
    if case == "key-file":
        assert "would sign without confirmation" in err
    elif case != "in-agent":
        assert "refusing to sign without confirmation" in err


@pytest.fixture
def agent_socket(tmp_path: Path) -> Iterator[Path]:
    path = tmp_path / "agent.sock"
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(path))
        server.listen()
        yield path


@pytest.mark.parametrize(
    "case",
    [
        "forwarded",
        "local-agent",
        "stale",
        "missing",
        "selection-changed",
        "plain-unset",
    ],
)
def test_delegated_agent(
    wrapper: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    tmp_path: Path,
    agent_socket: Path,
    capsys: pytest.CaptureFixture[str],
    case: str,
) -> None:
    links = tmp_path / "wlr-fwd"
    links.mkdir()
    (links / "kind").write_text(
        "local\n" if case == "selection-changed" else "remote\n"
    )
    link = links / "ssh-agent.sock"
    link.symlink_to(tmp_path / "gone.sock" if case == "missing" else agent_socket)
    monkeypatch.setenv("SSH_AUTH_SOCK", str(link))
    monkeypatch.setenv("TMUX", "tmux-test,1,0")
    peer = mocker.patch.object(
        wrapper,
        "socket_peer",
        return_value="ssh-agent" if case == "local-agent" else "sshd-session",
    )
    if case == "stale":
        monkeypatch.setenv("SSH_AUTH_SOCK", "/run/user/1000/ssh-agent")
    elif case == "plain-unset":
        monkeypatch.delenv("TMUX")
        monkeypatch.delenv("SSH_AUTH_SOCK")
        monkeypatch.setenv("SSH_CONNECTION", "192.0.2.1 1 192.0.2.2 22")
    result = wrapper.delegated_agent()
    err = capsys.readouterr().err
    if case == "forwarded":
        assert result == str(agent_socket)
        assert err == ""
        peer.assert_called_once_with(str(agent_socket))
        return
    assert result is None
    assert "refusing to sign without confirmation" in err
    expected = {
        "local-agent": "served by ssh-agent, not by sshd",
        "stale": f"SSH_AUTH_SOCK={link}",
        "missing": f"no agent at {link}",
        "selection-changed": "the selected machine changed",
        "plain-unset": "forwards no agent",
    }[case]
    assert expected in err


def test_delegated_signing_without_key_refuses(
    wrapper: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    monkeypatch.setattr(sys, "argv", [str(WRAPPER), "-Y", "sign", "-n", "git", "-"])
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"payload")))
    mocker.patch.object(wrapper, "description", return_value="payload description")
    mocker.patch.object(wrapper, "selection_kind", return_value="remote")
    mocker.patch.object(wrapper, "terminal_owner", return_value="other")
    run = mocker.patch.object(wrapper.subprocess, "run")
    assert wrapper.main() == 1
    run.assert_not_called()


@pytest.mark.skipif(sys.platform != "linux", reason="reads /proc")
def test_socket_peer_names_the_listening_process(
    wrapper: ModuleType, agent_socket: Path, tmp_path: Path
) -> None:
    assert wrapper.socket_peer(str(agent_socket)) == (
        Path("/proc/self/comm").read_text().strip()
    )
    assert wrapper.socket_peer(str(tmp_path / "missing.sock")) is None
