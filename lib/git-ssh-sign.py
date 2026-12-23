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
import socket
import stat
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

SSH_BIN = Path(__file__).resolve().parents[1] / "bin/ssh"


def capture(
    args: list[str], env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603
        args,
        check=False,
        env=env,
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


def controlling_terminal() -> str | None:
    """Return the device path of the controlling terminal, or None without one."""
    try:
        with open("/dev/tty", encoding="utf-8") as tty:
            if not tty.isatty():
                return None
    except OSError:
        return None
    result = capture(["ps", "-o", "tty=", "-p", str(os.getpid())])
    name = result.stdout.decode("utf-8", errors="replace").strip()
    if result.returncode or not name or name.startswith("?"):
        return None
    return name if name.startswith("/") else f"/dev/{name}"


def same_device(first: str, second: str) -> bool:
    try:
        return os.stat(first).st_rdev == os.stat(second).st_rdev
    except OSError:
        return False


def user_terminals() -> list[str]:
    """Return the terminals that the user sees and types in.

    These are the panes of the tmux server of this process and the terminal of the ssh or
    local-terminal session (see bin/ssh/wlr-fwd).
    """
    terminals = [
        value for name in ("SSH_TTY", "WLR_FWD_TTY") if (value := os.environ.get(name))
    ]
    if socket := os.environ.get("TMUX", "").split(",")[0]:
        panes = capture(["tmux", "-S", socket, "list-panes", "-a", "-F", "#{pane_tty}"])
        if panes.returncode == 0:
            terminals += panes.stdout.decode("utf-8", errors="replace").split()
    return terminals


def terminal_owner() -> str:
    """Return user, other, or none for the controlling terminal.

    A harness such as agy runs each command on a terminal of its own, which the user does not see
    and cannot type in. A prompt there waits without a limit, so only a known terminal is "user".
    """
    tty = controlling_terminal()
    if tty is None:
        return "none"
    if re.fullmatch(r"/dev/(tty[0-9]+|console)", tty) or any(
        same_device(tty, terminal) for terminal in user_terminals()
    ):
        return "user"
    return "other"


def confirm(text: str, kind: str) -> bool:
    owner = terminal_owner()
    if kind == "remote" and owner != "user":
        # The forwarding agent on the user's machine asks before each use of the key. Git shows
        # this output only when signing fails.
        where = "no terminal" if owner == "none" else "no terminal that the user sees"
        print(
            f"wlr-git-ssh-sign: {where} and the user is at another machine; "
            "signing without this dialog, the agent of that machine asks instead\n\n"
            f"{text}\n",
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
    if owner == "other":
        print(
            "wlr-git-ssh-sign: no usable confirmation UI, and the terminal belongs to another "
            "program (for example an agent harness), where the user cannot answer; "
            "refusing to sign",
            file=sys.stderr,
        )
        return False
    return terminal_confirmation(text)


def plain_ssh_shell() -> bool:
    return not os.environ.get("TMUX") and any(
        os.environ.get(name) for name in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY")
    )


def stale_agent_link() -> str | None:
    """Return the wlr-fwd agent link if SSH_AUTH_SOCK should be it but is not, else None.

    A plain ssh shell (not in tmux) uses the agent of its own connection, as `wlr-fwd kind` does.
    """
    if plain_ssh_shell():
        return None
    result = capture([str(SSH_BIN / "wlr-fwd"), "dir"])
    directory = result.stdout.decode("utf-8", errors="replace").strip()
    if result.returncode or not directory:
        return None
    link = os.path.join(directory, "ssh-agent.sock")
    current = os.environ.get("SSH_AUTH_SOCK", "")
    return None if current and os.path.normpath(current) == link else link


def stale_agent_message(link: str) -> str:
    # The process did not get the link, for example from a stale service environment, so the
    # request does not go to the machine that the user is at.
    return (
        f"SSH_AUTH_SOCK is {os.environ.get('SSH_AUTH_SOCK', '(unset)')}, not the "
        f"wlr-fwd link {link}; run the command with SSH_AUTH_SOCK={link}"
    )


def refuse_unconfirmed(reason: str) -> None:
    print(
        f"wlr-git-ssh-sign: refusing to sign without confirmation: {reason}",
        file=sys.stderr,
    )


# The process that listens on the socket of an agent that ssh forwards.
FORWARDING_PROCESSES = {"sshd", "sshd-session"}


def socket_peer(path: str) -> str | None:
    """Return the program name of the process that listens on a Unix socket, or None.

    The kernel gives the peer, so a link or a file name cannot hide another agent.
    """
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(2)
            client.connect(path)
            if sys.platform == "linux":
                pid, uid, _ = struct.unpack(
                    "3i",
                    client.getsockopt(
                        socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
                    ),
                )
                if uid != os.getuid():
                    return None
                return Path(f"/proc/{pid}/comm").read_text().strip()
            if sys.platform == "darwin":
                # SOL_LOCAL and LOCAL_PEERPID from <sys/un.h>.
                pid = client.getsockopt(0, 0x002)
            else:
                return None
    except OSError:
        return None
    result = capture(["ps", "-o", "comm=", "-p", str(pid)])
    name = result.stdout.decode("utf-8", errors="replace").strip()
    return os.path.basename(name) if result.returncode == 0 and name else None


def delegated_agent() -> str | None:
    """Return the socket of the forwarding agent that signs for a user at another machine.

    Without the dialog of this hook, only the confirmation of that agent protects the key. So
    return None, with a message, unless sshd serves the socket, that is, unless ssh forwards
    the agent. A local agent signs without a confirmation. The caller uses the returned path, not
    the link, so that a later change of the selection cannot move the request to another agent.
    The machine of the user must forward an agent that confirms each use (sshx forwards
    ssh-agent-fwd); this machine cannot check that.
    """
    current = os.environ.get("SSH_AUTH_SOCK", "")
    if plain_ssh_shell():
        if not current:
            refuse_unconfirmed("this ssh connection forwards no agent")
            return None
        path = current
    else:
        result = capture([str(SSH_BIN / "wlr-fwd"), "dir"])
        directory = result.stdout.decode("utf-8", errors="replace").strip()
        if result.returncode or not directory:
            refuse_unconfirmed("wlr-fwd dir failed")
            return None
        path = os.path.join(directory, "ssh-agent.sock")
        if not current or os.path.normpath(current) != os.path.normpath(path):
            refuse_unconfirmed(stale_agent_message(path))
            return None
    resolved = os.path.realpath(path)
    try:
        is_socket = stat.S_ISSOCK(os.stat(resolved).st_mode)
    except OSError:
        is_socket = False
    if not is_socket:
        refuse_unconfirmed(f"no agent at {path}")
        return None
    peer = socket_peer(resolved)
    if peer not in FORWARDING_PROCESSES:
        refuse_unconfirmed(
            f"{path} is not an agent that ssh forwards "
            f"(the socket is served by {peer or 'an unknown process'}, not by sshd)"
        )
        return None
    # The selection can change while this runs, so check it after the link was resolved.
    if selection_kind() != "remote":
        refuse_unconfirmed("the selected machine changed")
        return None
    return resolved


def load_key(keyfile: str, kind: str, agent: str | None = None) -> bool:
    """Make sure that the agent has the key. Return False if signing cannot work.

    With `agent` (from delegated_agent()), the user did not confirm here, and only that agent
    may sign.
    """
    delegated = agent is not None
    public = Path(keyfile)
    if public.suffix != ".pub" and Path(f"{public}.pub").is_file():
        public = Path(f"{public}.pub")
    private = public.with_suffix("") if public.suffix == ".pub" else public
    if not public.is_file():
        if delegated:
            refuse_unconfirmed(f"no key file {public}")
        return not delegated
    fingerprint = capture(["ssh-keygen", "-lf", str(public)])
    parts = fingerprint.stdout.split()
    if fingerprint.returncode or len(parts) < 2:
        if delegated:
            refuse_unconfirmed(f"cannot read {public}")
        return not delegated
    keys = capture(
        ["ssh-add", "-l"],
        {**os.environ, "SSH_AUTH_SOCK": agent} if agent is not None else None,
    )
    if keys.returncode == 0 and parts[1] in keys.stdout.split():
        return True
    if delegated:
        print(
            f"wlr-git-ssh-sign: cannot sign with {public}: the forwarded agent does not have this "
            "key, and a key file here would sign without confirmation; on your machine, run "
            "wlr-ssh-add",
            file=sys.stderr,
        )
        return False
    if kind != "local":
        # For a remote client, an identity slot has no private key file, so only the agent can
        # sign. With a hardware key file, ssh-keygen would use the hardware key of this machine,
        # which the user is not at. Another key file on disk can still sign here.
        if not private.is_file() or (
            parts[-1].startswith(b"(") and b"-SK" in parts[-1]
        ):
            link = stale_agent_link()
            if kind == "none":
                where = "no agent is forwarded (for example over mosh)"
            elif link:
                where = stale_agent_message(link)
            else:
                where = "the forwarded agent does not have this key; on your machine, run wlr-ssh-add"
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
    # The same condition as in confirm(), which then skips its own dialog.
    delegated = kind == "remote" and terminal_owner() != "user"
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
        keyfile = values.get("-f")
        if delegated and not keyfile:
            refuse_unconfirmed("no key (-f)")
            return 1
        if keyfile:
            # Make the identity slots that user.signingKey names, if nothing has made them yet.
            capture([str(SSH_BIN / "wlr-fwd"), "ensure"])
        agent: str | None = None
        env: dict[str, str] | None = None
        if delegated and keyfile:
            if (agent := delegated_agent()) is None:
                return 1
            env = {**os.environ, "SSH_AUTH_SOCK": agent}
            # Check and sign with one copy of the public key, without a private key beside it.
            # With -U, ssh-keygen signs only with the agent.
            public = Path(keyfile)
            if public.suffix != ".pub" and Path(f"{public}.pub").is_file():
                public = Path(f"{public}.pub")
            key = public.read_bytes()
            if b"PRIVATE KEY" in key:
                refuse_unconfirmed(
                    f"{public} is a private key and has no .pub file beside it"
                )
                return 1
            copy = Path(directory) / "signing-key.pub"
            copy.write_bytes(key)
            keyfile = str(copy)
            forwarded = [
                item
                for option, value in options
                for item in (
                    [option, keyfile if option == "-f" else value]
                    if value
                    else [option]
                )
            ]
            if "-U" not in values:
                forwarded.append("-U")
        if keyfile and not load_key(keyfile, kind, agent):
            return 1
        return subprocess.run(  # noqa: S603
            ["ssh-keygen", *forwarded, *snapshots],  # noqa: S607
            input=stdin_payload,
            env=env,
            check=False,
        ).returncode


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, getopt.GetoptError) as error:
        sys.exit(f"wlr-git-ssh-sign: {error}")
