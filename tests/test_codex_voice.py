import os
import select
import signal
import subprocess
import sys
import termios
import time
import wave
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from pytest_mock import MockerFixture

from wlrenv import codex_voice as voice

SPACE_UP = b'\x1b[32;1:3u'


@pytest.fixture
def session(tmp_path: Path, mocker: MockerFixture) -> Iterator[voice.Dictation]:
    if sys.platform != 'linux':
        pytest.skip('PipeWire capture uses Linux memfd')
    mocker.patch.object(voice, 'notify_error')
    mocker.patch.object(voice.subprocess, 'Popen').return_value.poll.return_value = None
    session = voice.Dictation(tmp_path, 'pw-record', 'transcribe-cli', 'model')
    yield session
    session.cancel()


def test_idle_capture_reused_on_confirmation(session: voice.Dictation) -> None:
    assert session.feed(b'x', 1) == b'x'
    assert not session.feed(b' ', 2)
    capture = session.capture
    assert capture is not None
    assert not session.recording
    assert isinstance(voice.notify_error, MagicMock)
    voice.notify_error.assert_not_called()
    write_audio(capture.wav, b'\x01\x00' * 512)
    assert not session.tick(2.55)
    for now in (2.6, 2.63, 2.66):
        assert not session.feed(b' ', now)
    assert session.recording
    assert session.capture is capture
    assert isinstance(voice.subprocess.Popen, MagicMock)
    assert voice.subprocess.Popen.call_count == 1
    assert not session.tick(3)
    assert session.transcribing is not None


def test_fast_typing_never_opens_mic(session: voice.Dictation) -> None:
    assert session.feed(b'one', 1) == b'one'
    assert not session.feed(b' ', 1.1)
    assert not session.tick(1.24)
    assert session.feed(b'two', 1.24) == b' two'
    assert not session.tick(2)
    assert isinstance(voice.subprocess.Popen, MagicMock)
    voice.subprocess.Popen.assert_not_called()


def test_delayed_capture_discarded_on_typing(session: voice.Dictation) -> None:
    assert session.feed(b'x', 1) == b'x'
    assert not session.feed(b' ', 1.9)
    assert session.capture is None
    assert not session.tick(2.06)
    capture = session.capture
    assert capture is not None
    assert session.feed(b'y', 2.2) == b' y'
    assert not capture.wav.exists()
    assert isinstance(capture.process, MagicMock)
    capture.process.kill.assert_called_once()
    assert isinstance(voice.notify_error, MagicMock)
    voice.notify_error.assert_not_called()
    assert session.transcribing is None


def test_capture_failure_does_not_break_typing(session: voice.Dictation) -> None:
    assert isinstance(voice.subprocess.Popen, MagicMock)
    voice.subprocess.Popen.side_effect = FileNotFoundError
    assert not session.feed(b' ', 1)
    assert session.feed(b'word', 1.4) == b' word'
    assert session.capture is None


@pytest.mark.parametrize('key', [b'a', b'word', b'\r', b'\x7f', b'\x1b[D'])
def test_next_key_flushes_space_immediately(
    session: voice.Dictation, key: bytes
) -> None:
    assert session.feed(b' ', 1) == b''
    assert session.feed(key, 1.05) == b' ' + key
    assert not session.tick(2)


def test_lone_tap(session: voice.Dictation) -> None:
    assert not session.feed(b' ', 1)
    assert not session.tick(1.6)
    assert session.tick(1 + voice.FIRST_REPEAT) == b' '
    assert session.capture is None
    assert isinstance(voice.subprocess.Popen, MagicMock)
    assert voice.subprocess.Popen.call_count == 1
    assert isinstance(voice.notify_error, MagicMock)
    voice.notify_error.assert_not_called()
    assert not session.tick(2)


def test_multiple_taps(session: voice.Dictation) -> None:
    assert not session.feed(b' ', 1)
    assert not session.feed(b' ', 1.1)
    assert session.feed(b'a', 1.2) == b'  a'
    assert not session.feed(b' ', 2)
    assert not session.feed(b' ', 2.3)
    assert session.tick(2.6) == b' '
    assert session.tick(3.1) == b' '


def test_backslash_enter_across_reads() -> None:
    keyboard = voice.Keyboard()
    assert keyboard.feed(b'one\\') == b'one\\'
    assert keyboard.feed(b'\rtwo\\\rthree\r') == b'\x7f\ntwo\\\x7f\nthree\r'
    # Retained history must never replay a previous Enter.
    assert keyboard.feed(b'\\\r') == b'\\\x7f\n'
    assert keyboard.feed(b'\r') == b'\r'


def test_only_immediate_typed_enter_continues() -> None:
    keyboard = voice.Keyboard()
    for data in (b'\\n', b'\\ \r', b'\\\x7f\r', b'\\\n', b'\x1b\\\r', b'\\\x1b[D\r'):
        assert keyboard.feed(data) == data


def test_paste_and_typed_keys_in_same_read() -> None:
    paste = voice.PASTE + b'\\\rtext\\' + voice.END_PASTE
    data = b'\\\r' + paste + b'\r\\\r'
    expected = b'\\\x7f\n' + paste + b'\r\\\x7f\n'
    for split in range(len(data) + 1):
        keyboard = voice.Keyboard()
        assert keyboard.feed(data[:split]) + keyboard.feed(data[split:]) == expected
        assert not keyboard.pasting


def test_pasted_spaces_are_literal(session: voice.Dictation) -> None:
    keyboard = voice.Keyboard()
    assert not session.feed(b' ', 1)
    assert session.feed(keyboard.feed(voice.PASTE[:4]), 1.1) == b' ' + voice.PASTE[:4]
    for chunk in [voice.PASTE[4:], *([b' '] * 10), voice.END_PASTE]:
        data = keyboard.feed(chunk)
        assert session.feed(data, 1.2, pasting=keyboard.pasting) == chunk
    assert not keyboard.pasting
    assert session.capture is None
    assert session.transcribing is None


def test_tap_then_hold_with_batched_repeats(session: voice.Dictation) -> None:
    assert not session.feed(b' ', 1)
    first = session.capture
    assert first is not None
    write_audio(first.wav, b'\x01\x00' * 512)
    assert not session.feed(b' ', 1.1)
    assert session.tick(1.4) == b' '
    assert session.capture is not None and session.capture is not first
    assert not voice.has_audio(session.capture.wav)
    assert not session.feed(b'   ', 1.7)
    assert session.recording
    assert not session.feed(b'\x1b', 1.8)
    assert not session.tick(3)


def hold_space(session: voice.Dictation) -> None:
    assert not session.feed(b' ', 1)
    # The relay calls tick even while waiting for the first repeat.
    for now in (1.1, 1.3, 1.5, 1.59):
        assert not session.tick(now)
    for now in (1.60, 1.63, 1.66):
        assert not session.feed(b' ', now)
    assert session.recording
    assert session.feed(b'    ', 1.7) == b''
    assert session.capture is not None


def write_audio(path: Path, samples: bytes) -> None:
    with wave.open(str(path), 'wb') as wav:
        wav.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        wav.writeframes(samples)


def test_release_and_transcribe(session: voice.Dictation) -> None:
    hold_space(session)
    assert session.capture is not None
    capture = session.capture
    recorder = capture.process
    assert isinstance(recorder, MagicMock)
    recorder.wait.return_value = 1
    write_audio(capture.wav, b'\x01\x00' * 512)
    assert not session.tick(1.8)
    assert session.recording
    assert not session.tick(2)
    recorder.send_signal.assert_called_once_with(signal.SIGINT)
    assert not session.recording
    assert isinstance(session.transcribing, MagicMock)
    session.transcribing.poll.return_value = session.transcribing.returncode = 0
    assert isinstance(voice.subprocess.Popen, MagicMock)
    call = voice.subprocess.Popen.call_args
    assert call.kwargs['pass_fds'] == (capture.fd,)
    args = call.args[0]
    assert args[-1] == str(capture.wav)
    assert not capture.wav.exists()
    assert args[args.index('-o') + 1] == str(session.result)
    session.result.write_bytes(b'hello\nworld!\n')
    assert session.tick(3) == voice.PASTE + b'hello world!' + voice.END_PASTE
    assert session.capture is None
    assert session.transcribing is None
    assert not session.result.exists()


@pytest.mark.parametrize('split', range(len(SPACE_UP) + 1))
def test_foot_space_release(session: voice.Dictation, split: int) -> None:
    # Foot with CSI >7u: one press, 41 repeats, then an explicit key-up.
    assert not session.feed(b' ', 1)
    assert session.capture is not None
    write_audio(session.capture.wav, b'\x01\x00' * 512)
    assert not session.feed(b' ' * 41 + SPACE_UP[:split], 1.6)
    assert not session.tick(1.6)
    if split < len(SPACE_UP):
        assert session.recording
        assert not session.feed(SPACE_UP[split:], 1.61)
    assert isinstance(session.transcribing, MagicMock)
    transcriber = session.transcribing
    assert not session.tick(2)
    assert not session.feed(SPACE_UP, 2.01)
    assert session.transcribing is transcriber
    assert isinstance(voice.subprocess.Popen, MagicMock)
    assert voice.subprocess.Popen.call_count == 2  # recorder and transcriber
    transcriber.poll.return_value = transcriber.returncode = 0
    session.result.write_bytes(b'draft')
    assert session.tick(2.1) == voice.PASTE + b'draft' + voice.END_PASTE
    assert not session.tick(3)


def test_late_release_during_transcription(session: voice.Dictation) -> None:
    hold_space(session)
    assert session.capture is not None
    write_audio(session.capture.wav, b'\x01\x00' * 512)
    assert not session.tick(2)
    transcriber = session.transcribing
    assert transcriber is not None
    for byte in SPACE_UP:
        assert not session.feed(bytes([byte]), 2.01)
        assert not session.tick(2.01)
    assert session.transcribing is transcriber


def test_foot_taps_and_typing(session: voice.Dictation) -> None:
    assert session.feed(b'one', 1) == b'one'
    assert not session.feed(b' ', 1.01)
    assert session.feed(SPACE_UP + b'two', 1.02) == b' two'
    assert session.feed(b' ' + SPACE_UP, 1.03) == b' '
    assert not session.feed(b' ', 1.04)
    assert session.feed(b'   indented', 1.05) == b'    indented'
    assert not session.tick(2)
    assert isinstance(voice.subprocess.Popen, MagicMock)
    voice.subprocess.Popen.assert_not_called()


def test_pasted_release_is_literal(session: voice.Dictation) -> None:
    paste = voice.PASTE + b'    ' + SPACE_UP + voice.END_PASTE
    for split in range(1, len(paste)):
        keyboard = voice.Keyboard()
        first = session.feed(keyboard.feed(paste[:split]), 1)
        pasting = keyboard.pasting
        rest = session.feed(keyboard.feed(paste[split:]), 1.01, pasting=pasting)
        assert first + rest == paste


def test_escape_batched_with_repeats_and_release(session: voice.Dictation) -> None:
    hold_space(session)
    assert not session.feed(b'  \x1b  ' + SPACE_UP, 1.8)
    assert not session.ignore_repeats
    assert not session.recording
    assert not session.transcribing
    assert session.feed(b' ' + SPACE_UP, 1.81) == b' '


def test_typing_batched_with_release_cancels_draft(session: voice.Dictation) -> None:
    hold_space(session)
    assert session.capture is not None
    write_audio(session.capture.wav, b'\x01\x00' * 512)
    assert session.feed(b'  ' + SPACE_UP + b'word', 1.8) == b'word'
    assert session.transcribing is None
    assert not session.tick(2)


@pytest.mark.parametrize('key', [b'\x1b[D', b'\x1b[32;2:3u'])
def test_other_input_still_cancels(session: voice.Dictation, key: bytes) -> None:
    hold_space(session)
    assert not session.feed(b'\x1b', 1.8)
    assert session.feed(key[1:], 1.81) == key
    assert session.capture is None
    assert session.transcribing is None


@pytest.mark.parametrize('key', [b'\x1b', b'\r', b'\n', b'x', b'\x03'])
def test_cancel(session: voice.Dictation, key: bytes) -> None:
    hold_space(session)
    assert session.feed(key, 1.8) == (key if key in (b'x', b'\x03') else b'')
    assert not session.tick(1.8 + voice.POLL_INTERVAL)
    assert session.capture is None
    assert session.transcribing is None
    assert not session.tick(3)


def test_recording_limit(session: voice.Dictation) -> None:
    hold_space(session)
    now = voice.LIMIT + 2
    assert not session.feed(b' ', now)
    assert not session.tick(now)
    assert not session.feed(b' ', now + 0.05)
    assert session.capture is None
    assert session.transcribing is None
    assert not session.tick(now + 0.5)
    assert not session.feed(b' ', now + 2)
    assert session.tick(now + 3) == b' '


def test_no_audio(session: voice.Dictation) -> None:
    hold_space(session)
    assert session.capture is not None
    session.capture.wav.write_bytes(bytes(44))
    assert not session.tick(2)
    assert session.capture is None
    assert session.transcribing is None


def test_no_terminal_controls_or_empty_pastes() -> None:
    assert not voice.transcript(b'')
    assert not voice.transcript(b' \n')
    data = voice.transcript(b'cat\x1b[201~\r\n\x03')
    assert data == voice.PASTE + b'cat[201~' + voice.END_PASTE


def test_escape_while_still_holding(session: voice.Dictation) -> None:
    hold_space(session)
    assert not session.feed(b'\x1b', 1.8)
    for now in (1.85, 1.9, 1.95, 2.0):
        assert not session.feed(b' ', now)
        session.tick(now)
    assert session.capture is None
    assert session.transcribing is None
    session.tick(2.4)
    assert not session.feed(b' ', 3.5)
    assert session.feed(b'x', 3.6) == b' x'


def test_escape_preempts_completed_transcript(session: voice.Dictation) -> None:
    hold_space(session)
    assert session.capture is not None
    write_audio(session.capture.wav, b'\x01\x00' * 512)
    assert not session.feed(SPACE_UP, 1.8)
    assert isinstance(session.transcribing, MagicMock)
    session.transcribing.poll.return_value = session.transcribing.returncode = 0
    session.result.write_bytes(b'late draft')
    assert not session.feed(b'\x1b', 1.9)
    assert not session.tick(1.91)
    assert not session.tick(2)
    assert session.transcribing is None


def test_failed_transcription_drops_partial_text(session: voice.Dictation) -> None:
    hold_space(session)
    assert session.capture is not None
    write_audio(session.capture.wav, b'\x01\x00' * 512)
    assert not session.tick(2)
    assert isinstance(session.transcribing, MagicMock)
    session.transcribing.poll.return_value = session.transcribing.returncode = 1
    session.result.write_bytes(b'partial text')
    assert not session.tick(3)
    assert not session.result.exists()


def test_muted_input(session: voice.Dictation) -> None:
    hold_space(session)
    assert session.capture is not None
    write_audio(session.capture.wav, bytes(64000))
    assert not session.tick(2)
    assert session.capture is None
    assert session.transcribing is None


def test_quiet_speech_after_silence(tmp_path: Path) -> None:
    path = tmp_path / 'delayed.wav'
    write_audio(path, bytes(64000) + b'\x01\x00')
    assert voice.has_audio(path)


def test_voice_cursor(
    session: voice.Dictation, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    cursor = voice.VoiceCursor()
    session.feed(b' ', 1)
    cursor.update(session, 1)
    assert not capsysbinary.readouterr().out  # an ordinary tap stays invisible
    session.feed(b'   ', 1.6)
    cursor.update(session, 1.6)
    cursor.update(session, 1.7)
    assert capsysbinary.readouterr().out == b'\x1b]12;#ed8796\x1b\\'

    assert session.capture is not None
    write_audio(session.capture.wav, b'\x01\x00' * 512)
    session.tick(2)
    cursor.update(session, 2)
    first = capsysbinary.readouterr().out
    assert first == b'\x1b]12;#91d7e3\x1b\\'
    cursor.update(session, 2.01)
    assert not capsysbinary.readouterr().out
    cursor.update(session, 2.15)
    next_frame = capsysbinary.readouterr().out
    assert next_frame.startswith(b'\x1b]12;#') and next_frame != first
    assert not session.feed(b'\x1b', 2.2)
    assert not session.tick(2.2 + voice.POLL_INTERVAL)
    cursor.update(session, 2.3)
    assert capsysbinary.readouterr().out == b'\x1b]112\x1b\\'
    assert isinstance(voice.notify_error, MagicMock)
    voice.notify_error.assert_not_called()


@pytest.mark.parametrize(
    'args', [['--keyboard-only'], ['recorder', 'transcribe', 'model']]
)
@pytest.mark.skipif(sys.platform != 'linux', reason='Linux input wrappers')
def test_continuation_only_in_tui(tmp_path: Path, args: list[str]) -> None:
    codex = tmp_path / 'codex'
    codex.write_text(
        f'#!{sys.executable}\n'
        r"""
import os, tty
tty.setraw(0)
for mode, expected in [(b'', b'\\\r'), (b'h', b'\\\x7f\n'), (b'l', b'\\\r')]:
    os.write(1, (b'\x1b[?2004' + mode if mode else b'') + b'ready')
    for byte in expected:
        assert os.read(0, 1) == bytes([byte])
"""
    )
    codex.chmod(0o755)
    master, slave = os.openpty()
    try:
        with subprocess.Popen(  # noqa: S603
            [sys.executable, voice.__file__, *args],
            stdin=slave,
            stdout=slave,
            env={'PATH': str(tmp_path), 'XDG_RUNTIME_DIR': str(tmp_path)},
        ) as proc:
            try:
                for _ in range(3):
                    output = b''
                    while b'ready' not in output:
                        assert select.select([master], [], [], 5)[0], output
                        output += os.read(master, 4096)
                    os.write(master, b'\\\r')
                assert proc.wait(timeout=5) == 0
            finally:
                if proc.poll() is None:
                    proc.kill()
    finally:
        os.close(slave)
        os.close(master)


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux voice wrapper')
def test_ctrl_z_suspends_wrapper_and_fg_resumes_codex(tmp_path: Path) -> None:
    # Like Codex, leave raw mode and suspend the entire foreground group.
    codex = tmp_path / 'codex'
    codex.write_text(
        f'#!{sys.executable}\n'
        'import os, signal, termios, tty\n'
        'assert os.tcgetpgrp(0) == os.getpgrp()\n'
        'saved = tty.setraw(0)\n'
        'os.write(1, b"ready")\n'
        'assert os.read(0, 1) == b"\\x1a"\n'
        'termios.tcsetattr(0, termios.TCSADRAIN, saved)\n'
        'os.write(1, b"left")\n'
        'os.kill(0, signal.SIGTSTP)\n'
        'tty.setraw(0)\n'
        'os.write(1, b"resumed")\n'
        'assert os.read(0, 1) == b"x"\n'
        'raise SystemExit(7)\n'
    )
    codex.chmod(0o755)
    master, slave = os.openpty()
    original = termios.tcgetattr(slave)
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, voice.__file__, 'recorder', 'transcribe', 'model'],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env={'PATH': str(tmp_path), 'XDG_RUNTIME_DIR': str(tmp_path)},
        process_group=0,
    )

    def read_until(marker: bytes) -> None:
        output = b''
        while marker not in output:
            assert select.select([master], [], [], 5)[0], output
            output += os.read(master, 4096)

    try:
        read_until(b'ready')
        os.write(master, b'\x1a')
        read_until(b'left')
        deadline = time.monotonic() + 5
        while True:
            pid, status = os.waitpid(proc.pid, os.WUNTRACED | os.WNOHANG)
            if pid:
                break
            assert time.monotonic() < deadline, 'wrapper did not suspend'
            time.sleep(0.01)
        assert os.WIFSTOPPED(status)
        assert os.WSTOPSIG(status) == signal.SIGTSTP
        assert termios.tcgetattr(slave) == original
        proc.send_signal(signal.SIGCONT)
        read_until(b'resumed')
        os.write(master, b'x')
        assert proc.wait(timeout=5) == 7
        assert termios.tcgetattr(slave) == original
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        os.close(slave)
        os.close(master)
