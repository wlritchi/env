"""Hold Space in the Codex TUI to dictate. Requires Linux, pw-record and transcribe.cpp."""

import errno
import os
import select
import shutil
import signal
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
        self.pasting = False
        self.tail = b''
        self.ignore_repeats = False

    def discard_capture(self) -> None:
        self.capture_at = None
        if self.capture:
            self.capture.close()
            self.capture = None

    def cancel(self) -> None:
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

    def tick(self, now: float) -> bytes:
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

    def feed(self, data: bytes, now: float) -> bytes:
        idle = now - self.last_input >= IDLE
        self.last_input = now
        # Track bracketed paste even if a marker straddles two reads.
        combined = self.tail + data
        self.tail = combined[-(len(PASTE) - 1) :]
        if PASTE in combined or END_PASTE in combined:
            self.pasting = combined.rfind(PASTE) > combined.rfind(END_PASTE)

        if not self.pasting and data and not data.strip(b' '):
            if self.recording or self.ignore_repeats:
                self.last_space = now
                return b''
            if not self.transcribing and (self.pending or len(data) == 1):
                # Buffer the trigger itself. A following non-space flushes it
                # immediately, before that key, without any synthetic Backspace.
                taps = self.expire_spaces(now)
                if not self.pending:
                    self.capture_at = now if idle else now + TYPING_DELAY
                    self.maybe_capture(now)
                self.last_space = now
                self.pending += len(data)
                if self.pending >= 4:  # initial press plus three repeats
                    self.pending = 0
                    self.confirm(now)
                return taps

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


def relay(master: int, voice: Dictation, cursor: VoiceCursor) -> None:
    def resize(*_: object) -> None:
        termios.tcsetwinsize(master, termios.tcgetwinsize(0))

    signal.signal(signal.SIGWINCH, resize)
    resize()
    # Limit outstanding input so a large paste cannot deadlock against a redraw.
    outgoing = bytearray()
    # Only interpret holds while the TUI accepts bracketed pastes. Leave
    # ordinary CLI commands and prompts outside the TUI alone.
    accepting_paste = False
    tail = b''
    os.set_blocking(master, False)
    while True:
        timeout = None
        if voice.capture_at is not None:
            timeout = max(0.0, voice.capture_at - time.monotonic())
        elif (
            voice.capture or voice.transcribing or voice.pending or voice.ignore_repeats
        ):
            timeout = POLL_INTERVAL
        inputs = [master] if len(outgoing) > 65536 else [master, 0]
        ready, writable, _ = select.select(
            inputs, [master] if outgoing else [], [], timeout
        )
        if master in ready:
            try:
                output = os.read(master, 65536)
            except OSError as error:
                if error.errno == errno.EIO:  # Linux closes the slave this way
                    return
                raise
            if not output:
                return
            combined = tail + output
            tail = combined[-7:]
            enable = combined.rfind(b'\x1b[?2004h')
            disable = combined.rfind(b'\x1b[?2004l')
            if max(enable, disable) >= 0:
                accepting_paste = enable > disable
                if not accepting_paste:
                    voice.cancel()
                    outgoing.extend(voice.flush())
            sys.stdout.buffer.write(output)
            sys.stdout.buffer.flush()
        now = time.monotonic()
        try:
            if 0 in ready:
                data = os.read(0, 65536)
                if not data:
                    return
                outgoing.extend(voice.feed(data, now) if accepting_paste else data)
            outgoing.extend(voice.tick(now))
        except (OSError, subprocess.TimeoutExpired) as error:
            voice.cancel()
            notify_error(f'Dictation failed: {error}')
        cursor.update(voice, now)
        if writable:
            with suppress(BlockingIOError):
                del outgoing[: os.write(master, outgoing)]


def terminate(signum: int, _frame: FrameType | None) -> None:
    raise SystemExit(128 + signum)


def main() -> int:
    recorder, transcriber, model, *args = sys.argv[1:]
    # Keep the attach override out of the daemon and any nested sessions.
    if os.environ.get('HYPERSPACE_CODEX_BIN') == 'wlr-codex-voice':
        del os.environ['HYPERSPACE_CODEX_BIN']
    codex = shutil.which('codex')
    if not codex:
        sys.exit('wlr-codex-voice requires codex on PATH')
    if not (os.isatty(0) and os.isatty(1)):
        os.execv(codex, [codex, *args])  # noqa: S606
    pid, master = os.forkpty()
    if not pid:
        os.execv(codex, [codex, *args])  # noqa: S606

    signal.signal(signal.SIGHUP, terminate)
    signal.signal(signal.SIGTERM, terminate)
    original = tty.setraw(0)
    try:
        with tempfile.TemporaryDirectory(dir=os.getenv('XDG_RUNTIME_DIR')) as directory:
            voice = Dictation(Path(directory), recorder, transcriber, model)
            cursor = VoiceCursor()
            try:
                relay(master, voice, cursor)
            finally:
                with suppress(OSError):  # the terminal may have disconnected
                    cursor.set_color(None)
                voice.cancel()
    finally:
        termios.tcsetattr(0, termios.TCSADRAIN, original)
        os.close(master)
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])


if __name__ == '__main__':
    sys.exit(main())
