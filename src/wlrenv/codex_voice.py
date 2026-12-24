"""Codex TUI input on Linux. Optional dictation uses pw-record and transcribe.cpp."""

import errno
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import termios
import time
import tty
import wave
from contextlib import suppress
from pathlib import Path
from types import FrameType

PASTE = b'\x1b[200~'
END_PASTE = b'\x1b[201~'
# Foot with Codex's CSI >7u sends plain spaces, then this key-up.
SPACE_UP = b'\x1b[32;1:3u'
# tmux reports repeated spaces without a key-up. Allow for niri's 600 ms
# initial repeat delay plus scheduling jitter, then use the shorter repeat gap.
IDLE = 1.0
TYPING_DELAY = 0.15
FIRST_REPEAT = 0.75
RELEASE = 0.22
LIMIT = 120
POLL_INTERVAL = 0.04


def notify_error(message: str) -> None:
    if notify := shutil.which('notify-send'):
        command = [notify, '-t', '2000', 'Codex', message]
    else:
        sys.stderr.write(f'\r\n{message}\r\n')
        return
    with suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run(  # noqa: S603
            command,
            timeout=0.5,
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def has_audio(path: Path) -> bool:
    # Nano can hallucinate entire sentences on a muted input. Check for
    # digital silence in the signed PCM payload without rejecting quiet speech.
    try:
        with wave.open(str(path), 'rb') as wav:
            while frames := wav.readframes(16000):
                if any(frames):
                    return True
    except (FileNotFoundError, EOFError, wave.Error):
        return False
    return False


def transcript(output: bytes) -> bytes:
    # No terminal controls, embedded paste delimiters, or synthetic Enter.
    text = ' '.join(output.decode(errors='replace').split())
    text = ''.join(c for c in text if c.isprintable()).strip()
    return PASTE + text.encode() + END_PASTE if text else b''


class Keyboard:
    """Translate a typed backslash followed by Enter, even across PTY reads."""

    # ESC backslash terminates terminal replies and can also mean Alt+backslash.
    events = re.compile(rb'\x1b\[20[01]~|(?<!\x1b)\\\r')

    def __init__(self) -> None:
        self.pasting = False
        self.tail = b''

    def feed(self, data: bytes) -> bytes:
        # Retain just enough history to recognize a split paste marker. The
        # backslash is visible immediately, so replace it with Backspace, Ctrl-J.
        start = len(self.tail)
        combined = self.tail + data
        self.tail = combined[-(len(PASTE) - 1) :]
        output = bytearray()
        for event in self.events.finditer(combined):
            if event.end() <= start:
                continue
            if event[0] in (PASTE, END_PASTE):
                self.pasting = event[0] == PASTE
            elif not self.pasting:
                output.extend(combined[start : event.end() - 1])
                output.extend(b'\x7f\n')
                start = event.end()
        if not output:
            return data
        output.extend(combined[start:])
        return bytes(output)


class Capture:
    """Give PipeWire a seekable in-memory WAV that a consumer can inherit."""

    def __init__(self, recorder: str) -> None:
        self.fd = os.memfd_create('codex-voice')
        self.wav = Path(f'/proc/self/fd/{self.fd}')
        try:
            self.process = subprocess.Popen(  # noqa: S603
                [
                    recorder,
                    '--rate',
                    '16000',
                    '--channels',
                    '1',
                    '--format',
                    's16',
                    '--sample-count',
                    str(16000 * LIMIT),
                    '--container',
                    'wav',
                    str(self.wav),
                ],
                pass_fds=(self.fd,),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except BaseException:
            os.close(self.fd)
            raise

    def finish(self) -> None:
        # pw-record exits 1 on SIGINT even after finalizing a valid WAV.
        self.process.send_signal(signal.SIGINT)
        self.process.wait(timeout=1)

    def close(self) -> None:
        try:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
        finally:
            os.close(self.fd)


class Dictation:
    def __init__(
        self, directory: Path, recorder: str, transcriber: str, model: str
    ) -> None:
        self.recorder = recorder
        self.capture: Capture | None = None
        self.capture_at: float | None = None
        self.last_input = -IDLE
        self.result = directory / 'result'
        self.transcribe = [
            transcriber,
            '-q',
            '-m',
            model,
            '-l',
            'en',
            '-o',
            str(self.result),
        ]
        self.transcribing: subprocess.Popen[bytes] | None = None
        self.recording = False
        self.deadline = 0.0
        self.pending = 0
        self.last_space = 0.0
        self.ignore_repeats = False
        self.release_prefix = b''

    def discard_capture(self) -> None:
        self.capture_at = None
        if self.capture:
            self.capture.close()
            self.capture = None

    def cancel(self) -> None:
        self.release_prefix = b''
        self.discard_capture()
        if self.transcribing:
            self.transcribing.kill()
            self.transcribing.wait()
            self.transcribing = None
        self.recording = False
        self.result.unlink(missing_ok=True)

    def maybe_capture(self, now: float) -> None:
        if self.capture_at is not None and now >= self.capture_at:
            self.capture_at = None
            # A tap must still type normally if the recorder is unavailable.
            # Retry and report startup failures only on a confirmed hold.
            with suppress(OSError):
                self.capture = Capture(self.recorder)

    def confirm(self, now: float) -> None:
        self.capture_at = None
        if not self.capture:
            self.capture = Capture(self.recorder)
        self.recording = True
        self.deadline = now + LIMIT

    def stop(self, now: float) -> None:
        assert self.capture
        self.capture.finish()
        if not has_audio(self.capture.wav):
            self.cancel()
            notify_error('No audio recorded. Check the PipeWire input.')
            return
        # Only -o contains plain text. stdout also includes CLI diagnostics.
        self.transcribing = subprocess.Popen(  # noqa: S603
            [*self.transcribe, str(self.capture.wav)],
            pass_fds=(self.capture.fd,),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.discard_capture()
        self.recording = False
        self.deadline = now + 60

    def timeout(self) -> float | None:
        if self.release_prefix:
            return max(0.0, self.last_input + POLL_INTERVAL - time.monotonic())
        if self.capture_at is not None:
            return max(0.0, self.capture_at - time.monotonic())
        if self.capture or self.transcribing or self.pending or self.ignore_repeats:
            return POLL_INTERVAL
        return None

    def tick(self, now: float) -> bytes:
        if self.release_prefix:
            # A lone Esc cancels. Wait one poll for a split key-up before
            # acting on it, even if the transcript has just finished.
            if now < self.last_input + POLL_INTERVAL:
                return b''
            data, self.release_prefix = self.release_prefix, b''
            return self.other_input(data)
        if (self.recording or self.transcribing) and now >= self.deadline:
            self.ignore_repeats = self.recording
            self.cancel()
            notify_error('Dictation timed out')
        elif self.recording:
            assert self.capture
            if self.capture.process.poll() is not None:
                self.cancel()
                self.ignore_repeats = True
                notify_error('Recorder stopped. Check the PipeWire input.')
            elif now - self.last_space >= RELEASE:
                self.stop(now)
        elif self.transcribing and self.transcribing.poll() is not None:
            data = (
                b''
                if self.transcribing.returncode
                else transcript(self.result.read_bytes())
            )
            self.cancel()
            if not data:
                notify_error('No transcript from Cohere Nano')
            return data
        if now - self.last_space >= RELEASE:
            self.ignore_repeats = False
        spaces = self.expire_spaces(now)
        self.maybe_capture(now)
        return spaces

    def expire_spaces(self, now: float) -> bytes:
        gap = now - self.last_space
        if gap >= FIRST_REPEAT:
            return self.flush()
        if self.pending > 1 and gap >= RELEASE:
            # The newest press could still become a hold. Don't carry audio
            # from an earlier, separate tap into that dictation.
            self.discard_capture()
            self.capture_at = now
            taps = self.pending - 1
            self.pending = 1
            return b' ' * taps
        return b''

    def flush(self) -> bytes:
        if self.pending:
            self.discard_capture()
        spaces = b' ' * self.pending
        self.pending = 0
        return spaces

    def spaces(self, count: int, now: float, *, idle: bool) -> bytes:
        if self.recording or self.ignore_repeats:
            self.last_space = now
            return b''
        # Buffer the trigger itself. A following non-space flushes it
        # immediately, before that key, without any synthetic Backspace.
        taps = self.expire_spaces(now)
        if not self.pending:
            self.capture_at = now if idle else now + TYPING_DELAY
            self.maybe_capture(now)
        self.last_space = now
        self.pending += count
        if self.pending >= 4:  # initial press plus three repeats
            self.pending = 0
            self.confirm(now)
        return taps

    def other_input(self, data: bytes) -> bytes:
        if self.recording:
            # Esc while Space is still down must not start a second recording.
            self.ignore_repeats = True
        if self.recording or self.transcribing:
            # Never insert a late transcript after the user moves to a menu,
            # another conversation, or the external editor.
            self.cancel()
            if data in (b'\x1b', b'\r', b'\n'):
                return b''
        return self.flush() + data

    def feed(self, data: bytes, now: float, *, pasting: bool = False) -> bytes:
        output = bytearray()
        if self.release_prefix and now >= self.last_input + POLL_INTERVAL:
            output.extend(self.tick(now))
        idle = now - self.last_input >= IDLE
        self.last_input = now
        data = self.release_prefix + data
        self.release_prefix = b''
        # Only parse leading repeats and releases. Once ordinary input (such
        # as a paste opener) starts, leave the rest of the read intact.
        while data and not pasting:
            holding = self.recording or self.ignore_repeats
            rest = data.lstrip(b' ')
            count = len(data) - len(rest)
            if count:
                if (
                    not holding
                    and rest
                    and not (rest.startswith(SPACE_UP) or SPACE_UP.startswith(rest))
                ):
                    break
                if (
                    holding
                    or self.pending
                    or (not rest and count == 1 and not self.transcribing)
                ):
                    output.extend(self.spaces(count, now, idle=idle))
                else:
                    # A tap batched with more input needs no capture.
                    output.extend(self.other_input(data[:count]))
                data = rest
                if not data:
                    break
            if data.startswith(SPACE_UP):
                self.ignore_repeats = False
                if self.recording:
                    self.stop(now)
                output.extend(self.flush())
                data = data[len(SPACE_UP) :]
                idle = False
            elif SPACE_UP.startswith(data) and (
                count or holding or self.transcribing or self.pending
            ):
                self.release_prefix = data
                return bytes(output)
            elif self.recording and data.startswith((b'\x1b ', b'\x1b\x1b')):
                # Esc can arrive alongside the next repeat or key-up.
                self.other_input(b'\x1b')
                data = data[1:]
            else:
                break
        if data:
            output.extend(self.other_input(data))
        return bytes(output)


class VoiceCursor:
    """Animate the actual cursor, leaving the TUI's text and position alone."""

    # Start bright and reach deep blue in 200 ms, even for short transcripts.
    FADE = ('#91d7e3', '#88cde7', '#71b8ed', '#539bec', '#3d85dd', '#337bd1')
    PULSE = FADE + FADE[-2:0:-1]

    def __init__(self) -> None:
        self.color: str | None = None
        self.started: float | None = None

    def update(self, voice: Dictation, now: float) -> None:
        if voice.transcribing is not None:
            if self.started is None:
                self.started = now
            frame = int((now - self.started) / POLL_INTERVAL) % len(self.PULSE)
            self.set_color(self.PULSE[frame])
        else:
            self.started = None
            self.set_color('#ed8796' if voice.recording else None)

    def set_color(self, color: str | None) -> None:
        if color == self.color:
            return
        self.color = color
        # OSC 12 and 112 set and restore the terminal's configured cursor
        # color. Both work through tmux without passthrough or pane commands.
        sequence = f'\x1b]12;{color}\x1b\\' if color else '\x1b]112\x1b\\'
        sys.stdout.buffer.write(sequence.encode())
        sys.stdout.buffer.flush()


def run_job(codex: str, args: list[str], control: socket.socket) -> int:
    # forkpty's session leader has an orphaned process group. Linux discards
    # SIGTSTP there, so give Codex its own foreground job, as a shell would.
    pid = os.fork()
    if not pid:
        os.setpgrp()
        previous = signal.signal(signal.SIGTTOU, signal.SIG_IGN)
        os.tcsetpgrp(0, os.getpgrp())
        signal.signal(signal.SIGTTOU, previous)
        os.execv(codex, [codex, *args])  # noqa: S606

    while True:
        _, status = os.waitpid(pid, os.WUNTRACED)
        if not os.WIFSTOPPED(status):
            return os.waitstatus_to_exitcode(status)
        control.sendall(b'S')
        if not control.recv(1):
            return 1
        os.killpg(pid, signal.SIGCONT)


def relay(
    master: int, control: int, voice: Dictation | None, cursor: VoiceCursor
) -> bool:
    """Return True when the foreground job stops, False when the relay ends."""

    def resize(*_: object) -> None:
        termios.tcsetwinsize(master, termios.tcgetwinsize(0))

    signal.signal(signal.SIGWINCH, resize)
    resize()
    # Limit outstanding input so a large paste cannot deadlock against a redraw.
    outgoing = bytearray()
    # Only interpret shortcuts while the TUI accepts bracketed pastes. Leave
    # ordinary CLI commands and prompts outside the TUI alone.
    keyboard: Keyboard | None = None
    tail = b''
    sources = [master, control]
    os.set_blocking(master, False)
    while True:
        timeout = voice.timeout() if voice else None
        inputs = sources if len(outgoing) > 65536 else [*sources, 0]
        ready, writable, _ = select.select(
            inputs, [master] if outgoing else [], [], timeout
        )
        if master in ready:
            try:
                output = os.read(master, 65536)
            except OSError as error:
                if error.errno == errno.EIO:  # Linux closes the slave this way
                    return False
                raise
            if not output:
                return False
            combined = tail + output
            tail = combined[-7:]
            enable = combined.rfind(b'\x1b[?2004h')
            disable = combined.rfind(b'\x1b[?2004l')
            if max(enable, disable) >= 0:
                keyboard = Keyboard() if enable > disable else None
                if not keyboard and voice:
                    voice.cancel()
                    outgoing.extend(voice.flush())
            sys.stdout.buffer.write(output)
            sys.stdout.buffer.flush()
        elif control in ready:
            # Drain the TUI's terminal reset before handing back the terminal.
            if os.read(control, 1):
                return True
            # Wait for PTY EOF. Closing the master now could send SIGHUP
            # to the session leader before it exits with the job's status.
            sources.remove(control)
        now = time.monotonic()
        data = b''
        # A read can begin in a paste and contain its closing delimiter.
        pasting = keyboard is not None and keyboard.pasting
        if 0 in ready:
            data = os.read(0, 65536)
            if not data:
                return False
            if keyboard:
                data = keyboard.feed(data)
        if voice:
            try:
                if data and keyboard:
                    data = voice.feed(data, now, pasting=pasting)
                outgoing.extend(data)
                outgoing.extend(voice.tick(now))
            except (OSError, subprocess.TimeoutExpired) as error:
                voice.cancel()
                notify_error(f'Dictation failed: {error}')
            cursor.update(voice, now)
        else:
            outgoing.extend(data)
        if writable:
            with suppress(BlockingIOError):
                del outgoing[: os.write(master, outgoing)]


def run_relay(
    master: int, control: int, voice_args: tuple[str, str, str] | None
) -> bool:
    if not voice_args:
        return relay(master, control, None, VoiceCursor())
    with tempfile.TemporaryDirectory(dir=os.getenv('XDG_RUNTIME_DIR')) as directory:
        voice = Dictation(Path(directory), *voice_args)
        cursor = VoiceCursor()
        try:
            return relay(master, control, voice, cursor)
        finally:
            with suppress(OSError):  # the terminal may have disconnected
                cursor.set_color(None)
            voice.cancel()


def terminate(signum: int, _frame: FrameType | None) -> None:
    raise SystemExit(128 + signum)


def main() -> int:
    if sys.argv[1] == '--keyboard-only':
        voice_args = None
        args = sys.argv[2:]
    else:
        recorder, transcriber, model, *args = sys.argv[1:]
        voice_args = (recorder, transcriber, model)
    # Keep the attach override out of the daemon and any nested sessions.
    if os.environ.get('HYPERSPACE_CODEX_BIN') in ('wlr-codex-voice', 'wlr-codex-input'):
        del os.environ['HYPERSPACE_CODEX_BIN']
    codex = shutil.which('codex')
    if not codex:
        sys.exit('The Codex input wrapper requires codex on PATH')
    if not (os.isatty(0) and os.isatty(1)):
        os.execv(codex, [codex, *args])  # noqa: S606
    control, job = socket.socketpair()
    pid, master = os.forkpty()
    if not pid:
        control.close()
        with job:
            return run_job(codex, args, job)
    job.close()

    signal.signal(signal.SIGHUP, terminate)
    signal.signal(signal.SIGTERM, terminate)
    original = tty.setraw(0)
    try:
        while run_relay(master, control.fileno(), voice_args):
            # Hyperspace detaches when its child stops. A shell can
            # resume us with fg, in which case continue the same TUI.
            termios.tcsetattr(0, termios.TCSADRAIN, original)
            os.kill(os.getpid(), signal.SIGTSTP)
            tty.setraw(0)
            control.sendall(b'C')
    finally:
        control.close()
        os.close(master)
        termios.tcsetattr(0, termios.TCSADRAIN, original)
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])


if __name__ == '__main__':
    sys.exit(main())
