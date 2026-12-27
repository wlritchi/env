import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "machines/hyperspace-launcher-start.bash"


@pytest.fixture
def tools(tmp_path: Path) -> Path:
    tools = tmp_path / "tools"
    tools.mkdir()
    # The launcher prints the variables that its sessions get.
    launcher = tools / "hyperspace"
    launcher.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "names = ('SSH_AUTH_SOCK', 'SSH_SK_HELPER', 'SSH_AGENT_PID')\n"
        "print(json.dumps({'args': sys.argv[1:], **{n: os.environ.get(n) for n in names}}))\n"
    )
    launcher.chmod(0o755)
    fwd = tools / "ssh" / "wlr-fwd"
    fwd.parent.mkdir()
    fwd.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >>{tmp_path}/wlr-fwd.log\n'
        '[ -z "$FAIL" ] || exit 1\n'
        f'[ "$1" != dir ] || echo {tmp_path}/fwd/\n'
    )
    fwd.chmod(0o755)
    return tools


def start(
    tools: Path, tmp_path: Path, **environment: str
) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "WLR_HYPERSPACE": str(tools / "hyperspace"),
        "WLR_FWD": str(tools / "ssh" / "wlr-fwd"),
        # A stale value from the service manager.
        "SSH_AUTH_SOCK": "/run/user/1000/ssh-agent",
        "SSH_AGENT_PID": "1234",
        **environment,
    }
    return subprocess.run(  # noqa: S603
        ["bash", "-euo", "pipefail", str(SCRIPT)],  # noqa: S607
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_sessions_get_the_wlr_fwd_links(tools: Path, tmp_path: Path) -> None:
    # An environment file cannot replace the links either.
    env_file = tmp_path / "launcher.env"
    env_file.write_text("SSH_AUTH_SOCK=/tmp/other-agent\n")
    result = start(tools, tmp_path, WLR_HYPERSPACE_ENV_FILE=str(env_file))
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == (
        '{"args": ["--quiet", "launcher", "--stay"], '
        f'"SSH_AUTH_SOCK": "{tmp_path}/fwd/ssh-agent.sock", '
        f'"SSH_SK_HELPER": "{tools}/ssh/wlr-sk-helper", "SSH_AGENT_PID": null}}'
    )
    # ensure makes the links before a session uses them.
    assert (tmp_path / "wlr-fwd.log").read_text() == "dir\nensure\n"


def test_wlr_fwd_failure_keeps_the_environment(tools: Path, tmp_path: Path) -> None:
    result = start(tools, tmp_path, FAIL="1")
    assert result.returncode == 0, result.stderr
    assert '"SSH_AUTH_SOCK": "/run/user/1000/ssh-agent"' in result.stdout
    assert "wlr-fwd failed" in result.stderr


def test_without_wlr_fwd(tools: Path, tmp_path: Path) -> None:
    result = start(tools, tmp_path, WLR_FWD=str(tmp_path / "missing"))
    assert result.returncode == 0, result.stderr
    assert '"SSH_AUTH_SOCK": "/run/user/1000/ssh-agent"' in result.stdout
    assert not (tmp_path / "wlr-fwd.log").exists()


def test_resume_held(tools: Path, tmp_path: Path) -> None:
    result = start(tools, tmp_path, WLR_HYPERSPACE_RESUME_HELD="1")
    assert result.returncode == 0, result.stderr
    assert '"args": ["--quiet", "launcher", "--stay", "--resume-held"]' in result.stdout
