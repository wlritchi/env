#!/usr/bin/env -S uv run -qs
# vim: filetype=python

# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///

# Dependencies: git, ssh-keygen, ssh-add; wayprompt or osascript for GUI confirmation;
# bin/ssh/wlr-fwd and bin/ssh/wlr-ssh-add (see docs/specs/2026-11-29-agent-selection-design.md).

import getopt
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SSH_BIN = Path(__file__).resolve().parents[1] / "bin/ssh"


def capture(args: list[str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603
        args,
        check=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )


def git(*args: str) -> str:
    result = capture(["git", *args])
    return (
        result.stdout.decode("utf-8", errors="replace").strip()
        if result.returncode == 0
        else ""
    )


def display(text: str) -> str:
    # Escape control characters so payload text cannot hide dialog content.
    return "".join(
        c if c in "\n\t" or c.isprintable() else ascii(c)[1:-1] for c in text
    )


def description(payload: bytes) -> str:
    headers, _, message = payload.decode("utf-8", errors="replace").partition("\n\n")
    fields: dict[str, list[str]] = {}
    for line in headers.splitlines():
        if line and not line.startswith(" "):
            key, _, value = line.partition(" ")
            fields.setdefault(key, []).append(value)

    def field(name: str) -> str:
        return fields.get(name, [""])[0]

    context = [
        f"Repository: {git('rev-parse', '--show-toplevel') or git('rev-parse', '--absolute-git-dir') or '(not a repository)'}",
        f"Working directory: {Path.cwd()}",
        f"Branch: {git('symbolic-ref', '--quiet', '--short', 'HEAD') or '(detached or unavailable)'}",
    ]
    if field("tree") and field("author"):
        context += [f"Author: {field('author')}", f"Committer: {field('committer')}"]
        tree = field("tree")
        parent = field("parent")
        summary = ""
        if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", tree) and (
            not parent or re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", parent)
        ):
            # Compare the signed tree with its first parent, not the live index.
            base = parent or git("hash-object", "-t", "tree", "--stdin")
            if base:
                summary = git(
                    "diff",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--stat=72,40,12",
                    base,
                    tree,
                    "--",
                )
        context += [
            "Changes (against first parent, or empty tree):",
            summary or "(no changes or summary unavailable)",
        ]
    elif field("object") and field("tag"):
        context += [
            f"Tag: {field('tag')}",
            f"Tagger: {field('tagger')}",
            f"Target: {field('type')} {field('object')}",
        ]
    else:
        context.append("Unrecognized signing payload (full text below):")
        message = payload.decode("utf-8", errors="replace")
    return display("\n".join([*context, "", "Message:", message]))


def gui_confirmation(args: list[str], cancelled: set[int]) -> bool | None:
    try:
        result = subprocess.run(  # noqa: S603
            args,
            check=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
        )
    except OSError as error:
        print(f"wlr-git-ssh-sign: {args[0]} unavailable: {error}", file=sys.stderr)
        return None
    if result.returncode == 0:
        return True
    if result.returncode in cancelled:
        return False
    detail = display(result.stderr.decode("utf-8", errors="replace").strip())
    print(
        f"wlr-git-ssh-sign: {args[0]} failed ({result.returncode}): {detail}",
        file=sys.stderr,
    )
    return None


def terminal_confirmation(text: str) -> bool:
    try:
        with (
            open("/dev/tty", encoding="utf-8") as reader,
            open("/dev/tty", "w", encoding="utf-8") as tty,
        ):
            if not reader.isatty() or not tty.isatty():
                raise OSError("/dev/tty is not a terminal")
            tty.write(f"Confirm Git signature\n\n{text}\n\n")
            while True:
                tty.write("Type Sign to sign, or Cancel to cancel: ")
                tty.flush()
                answer = reader.readline()
                if not answer or answer.strip().casefold() == "cancel":
                    return False
                if answer.strip() == "Sign":
                    return True
    except OSError as error:
        print(
            f"wlr-git-ssh-sign: no usable confirmation UI or controlling terminal; "
            f"refusing to sign: {error}",
            file=sys.stderr,
        )
        return False


def selection_kind() -> str:
    """Return local, remote, or none for the machine that the user is at.

    In a tmux pane, SSH_CONNECTION shows how the pane started, not where the user is now, so
    ask wlr-fwd.
    """
    result = capture([str(SSH_BIN / "wlr-fwd"), "kind"])
    kind = result.stdout.decode("utf-8", errors="replace").strip()
    if result.returncode == 0 and kind in {"local", "remote", "none"}:
        return kind
    remote = any(
        os.environ.get(name) for name in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY")
    )
    return "remote" if remote else "local"


def has_terminal() -> bool:
    try:
        with open("/dev/tty", encoding="utf-8") as tty:
            return tty.isatty()
    except OSError:
        return False


def confirm(text: str, kind: str) -> bool:
    if kind == "remote" and not has_terminal():
        # The forwarding agent on the user's machine asks before each use of the key.
        print(
            "wlr-git-ssh-sign: no terminal and the user is at another machine; "
            "signing without this dialog, the agent of that machine asks instead",
            file=sys.stderr,
        )
        return True
    if kind == "local":
        if os.environ.get("WAYLAND_DISPLAY"):
            result = gui_confirmation(
                [
                    "wayprompt",
                    "--title",
                    "Confirm Git signature",
                    "--description",
                    text,
                    "--button-ok",
                    "Sign",
                    "--button-cancel",
                    "Cancel",
                ],
                {10, 20},
            )
            if result is not None:
                return result
        if sys.platform == "darwin":
            # Pass payload text as data, not as AppleScript source.
            script = '''on run argv
try
    display dialog (item 1 of argv) with title "Confirm Git signature" buttons {"Cancel", "Sign"} default button "Sign" cancel button "Cancel"
    return "sign"
on error number -128
    return "cancel"
end try
end run'''
            try:
                result = subprocess.run(  # noqa: S603
                    ["osascript", "-e", script, text],  # noqa: S607
                    check=False,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                )
            except OSError as error:
                print(
                    f"wlr-git-ssh-sign: osascript unavailable: {error}", file=sys.stderr
                )
            else:
                if result.returncode == 0:
                    return result.stdout.strip() == b"sign"
                print(
                    "wlr-git-ssh-sign: osascript failed: "
                    + display(result.stderr.decode("utf-8", errors="replace").strip()),
                    file=sys.stderr,
                )
    return terminal_confirmation(text)


def load_key(keyfile: str, kind: str) -> bool:
    """Make sure that the agent has the key. Return False if signing cannot work."""
    public = Path(keyfile)
    if public.suffix != ".pub" and Path(f"{public}.pub").is_file():
        public = Path(f"{public}.pub")
    private = public.with_suffix("") if public.suffix == ".pub" else public
    if not public.is_file():
        return True
    fingerprint = capture(["ssh-keygen", "-lf", str(public)])
    parts = fingerprint.stdout.split()
    if fingerprint.returncode or len(parts) < 2:
        return True
    keys = capture(["ssh-add", "-l"])
    if keys.returncode == 0 and parts[1] in keys.stdout.split():
        return True
    if kind != "local":
        # For a remote client, an identity slot has no private key file, so only the agent can
        # sign. With a hardware key file, ssh-keygen would use the hardware key of this machine,
        # which the user is not at. Another key file on disk can still sign here.
        if not private.is_file() or (
            parts[-1].startswith(b"(") and b"-SK" in parts[-1]
        ):
            where = (
                "no agent is forwarded (for example over mosh)"
                if kind == "none"
                else "the forwarded agent does not have this key; on your machine, run wlr-ssh-add"
            )
            print(
                f"wlr-git-ssh-sign: cannot sign with {public}: {where}", file=sys.stderr
            )
            return False
        return True
    if not private.is_file():
        return True
    loader = SSH_BIN / "wlr-ssh-add"
    if loader.is_file():
        subprocess.run([str(loader), str(private)], check=False)  # noqa: S603
    else:
        # ssh-add permits passphrase retries. Keep ssh-keygen as the fallback.
        subprocess.run(["ssh-add", str(private)], check=False)  # noqa: S603, S607
    return True


def main() -> int:
    args = sys.argv[1:]
    # Parse option arguments before looking for the signing operation.
    options, files = getopt.gnu_getopt(
        args,
        "ABCD:E:F:GI:J:KL:M:N:O:P:QR:ST:UV:W:XY:Z:a:b:cde:f:ghiklm:n:opqr:s:t:uvwyz:",
    )
    values = dict(options)
    if values.get("-Y") != "sign":
        os.execvp("ssh-keygen", ["ssh-keygen", *args])  # noqa: S606, S607
    forwarded = [
        item
        for option, value in options
        for item in ([option, value] if value else [option])
    ]
    stdin_payload: bytes | None = None
    kind = selection_kind()
    with tempfile.TemporaryDirectory(prefix="git-sign-") as directory:
        snapshots: list[str] = []
        for index, filename in enumerate(files or ["-"]):
            if filename == "-":
                payload = (
                    sys.stdin.buffer.read() if stdin_payload is None else stdin_payload
                )
                stdin_payload = payload
                snapshots.append("-")
            else:
                original = Path(filename).absolute()
                payload = original.read_bytes()
                snapshot = Path(directory) / str(index)
                snapshot.write_bytes(payload)
                # Keep ssh-keygen's output path and overwrite confirmation behavior.
                Path(f"{snapshot}.sig").symlink_to(f"{original}.sig")
                snapshots.append(str(snapshot))
            if not confirm(description(payload), kind):
                return 1
        if keyfile := values.get("-f"):
            # Make the identity slots that user.signingKey names, if nothing has made them yet.
            capture([str(SSH_BIN / "wlr-fwd"), "ensure"])
            if not load_key(keyfile, kind):
                return 1
        return subprocess.run(  # noqa: S603
            ["ssh-keygen", *forwarded, *snapshots],  # noqa: S607
            input=stdin_payload,
            check=False,
        ).returncode


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, getopt.GetoptError) as error:
        sys.exit(f"wlr-git-ssh-sign: {error}")
