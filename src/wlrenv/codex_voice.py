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
FIRST_REPEAT = 0.75
RELEASE = 0.22
LIMIT = 120


def status(message: str) -> None:
    pane = os.getenv('TMUX_PANE')
    if pane and (tmux := shutil.which('tmux')):
        command = [tmux, 'display-message', '-t', pane, '-d', '2000', message]
    elif notify := shutil.which('notify-send'):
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


class Dictation:
    def __init__(
        self, directory: Path, recorder: str, transcriber: str, model: str
    ) -> None:
        self.wav = directory / 'voice.wav'
        self.result = directory / 'result'
        self.record = [
            recorder,
            '--rate',
            '16000',
            '--channels',
            '1',
            '--format',
            's16',
            '--sample-count',
            str(16000 * LIMIT),
            str(self.wav),
        ]
        self.transcribe = [
            transcriber,
            '-q',
            '-m',
            model,
            '-l',
            'en',
            '-o',
            str(self.result),
            str(self.wav),
        ]
        self.process: subprocess.Popen[bytes] | None = None
        self.recording = False
        self.deadline = 0.0
        self.pending = 0
        self.last_space = 0.0
        self.pasting = False
        self.tail = b''
        self.ignore_repeats = False

    def cancel(self) -> None:
        if self.process:
            self.process.kill()
            self.process.wait()
            self.process = None
        self.recording = False
        self.wav.unlink(missing_ok=True)
        self.result.unlink(missing_ok=True)

    def start(self, now: float) -> None:
        self.process = subprocess.Popen(  # noqa: S603
            self.record,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.recording = True
        self.deadline = now + LIMIT
        status('Recording · release Space to transcribe · Esc cancels')

    def stop(self, now: float) -> None:
        assert self.process
        self.process.send_signal(signal.SIGINT)
        # pw-record exits 1 on SIGINT even after finalizing a valid WAV.
        self.process.wait(timeout=1)
        if not has_audio(self.wav):
            self.cancel()
            status('No audio recorded. Check the PipeWire input.')
            return
        # Only -o contains plain text. stdout also includes CLI diagnostics.
        self.process = subprocess.Popen(  # noqa: S603
            self.transcribe,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.recording = False
        self.deadline = now + 60
        status('Transcribing · Esc cancels')

    def tick(self, now: float) -> bytes:
        if self.process:
            if now >= self.deadline:
                self.ignore_repeats = self.recording
                self.cancel()
                status('Dictation timed out')
            elif self.recording:
                if self.process.poll() is not None:
                    self.cancel()
                    self.ignore_repeats = True
                    status('Recorder stopped. Check the PipeWire input.')
                elif now - self.last_space >= RELEASE:
                    self.stop(now)
            elif self.process.poll() is not None:
                data = (
                    b''
                    if self.process.returncode
                    else transcript(self.result.read_bytes())
                )
                self.cancel()
                status('Draft inserted' if data else 'No transcript from Cohere Nano')
                return data
        if now - self.last_space >= RELEASE:
            self.ignore_repeats = False
        return self.expire_spaces(now)

    def expire_spaces(self, now: float) -> bytes:
        gap = now - self.last_space
        if gap >= FIRST_REPEAT:
            return self.flush()
        if self.pending > 1 and gap >= RELEASE:
            # Separate taps. The newest press could still become a hold.
            taps = self.pending - 1
            self.pending = 1
            return b' ' * taps
        return b''

    def flush(self) -> bytes:
        spaces = b' ' * self.pending
        self.pending = 0
        return spaces

    def feed(self, data: bytes, now: float) -> bytes:
        # Track bracketed paste even if a marker straddles two reads.
        combined = self.tail + data
        self.tail = combined[-(len(PASTE) - 1) :]
        if PASTE in combined or END_PASTE in combined:
            self.pasting = combined.rfind(PASTE) > combined.rfind(END_PASTE)

        if not self.pasting and data and not data.strip(b' '):
            if self.recording or self.ignore_repeats:
                self.last_space = now
                return b''
            if not self.process and (self.pending or len(data) == 1):
                # Buffer the trigger itself. A following non-space flushes it
                # immediately, before that key, without any synthetic Backspace.
                taps = self.expire_spaces(now)
                self.last_space = now
                self.pending += len(data)
                if self.pending >= 4:  # initial press plus three repeats
                    self.pending = 0
                    self.start(now)
                return taps

        if self.recording:
            # Esc while Space is still down must not start a second recording.
            self.ignore_repeats = True
        if self.process:
            # Never insert a late transcript after the user moves to a menu,
            # another conversation, or the external editor.
            self.cancel()
            status('Dictation cancelled')
            if data in (b'\x1b', b'\r', b'\n'):
                return b''
        return self.flush() + data


def relay(master: int, voice: Dictation) -> None:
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
        timeout = (
            0.04 if voice.process or voice.pending or voice.ignore_repeats else None
        )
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
            status(f'Dictation failed: {error}')
        if writable:
            with suppress(BlockingIOError):
                del outgoing[: os.write(master, outgoing)]


def terminate(signum: int, _frame: FrameType | None) -> None:
    raise SystemExit(128 + signum)


def main() -> int:
    recorder, transcriber, model, *args = sys.argv[1:]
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
            try:
                relay(master, voice)
            finally:
                voice.cancel()
    finally:
        termios.tcsetattr(0, termios.TCSADRAIN, original)
        os.close(master)
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])


if __name__ == '__main__':
    sys.exit(main())
