import signal
import wave
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from pytest_mock import MockerFixture

from wlrenv import codex_voice as voice


@pytest.fixture
def session(tmp_path: Path, mocker: MockerFixture) -> voice.Dictation:
    mocker.patch.object(voice, 'status')
    mocker.patch.object(voice.subprocess, 'Popen')
    return voice.Dictation(tmp_path, 'pw-record', 'transcribe-cli', 'model')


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
    assert not session.tick(2)


def test_multiple_taps(session: voice.Dictation) -> None:
    assert not session.feed(b' ', 1)
    assert not session.feed(b' ', 1.1)
    assert session.feed(b'a', 1.2) == b'  a'
    assert not session.feed(b' ', 2)
    assert not session.feed(b' ', 2.3)
    assert session.tick(2.6) == b' '
    assert session.tick(3.1) == b' '


def test_pasted_spaces_are_literal(session: voice.Dictation) -> None:
    assert not session.feed(b' ', 1)
    assert session.feed(voice.PASTE[:4], 1.1) == b' ' + voice.PASTE[:4]
    for chunk in [voice.PASTE[4:], *([b' '] * 10), voice.END_PASTE]:
        assert session.feed(chunk, 1.2) == chunk
    assert not session.pasting
    assert session.process is None


def test_tap_then_hold_with_batched_repeats(session: voice.Dictation) -> None:
    assert not session.feed(b' ', 1)
    assert not session.feed(b' ', 1.1)
    assert session.tick(1.4) == b' '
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
    assert isinstance(session.process, MagicMock)
    session.process.poll.return_value = None


def write_audio(path: Path, samples: bytes) -> None:
    with wave.open(str(path), 'wb') as wav:
        wav.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        wav.writeframes(samples)


def test_release_and_transcribe(session: voice.Dictation) -> None:
    hold_space(session)
    recorder = session.process
    assert isinstance(recorder, MagicMock)
    recorder.wait.return_value = 1
    write_audio(session.wav, b'\x01\x00' * 512)
    assert not session.tick(1.8)
    assert session.recording
    assert not session.tick(2)
    recorder.send_signal.assert_called_once_with(signal.SIGINT)
    assert not session.recording
    assert isinstance(session.process, MagicMock)
    session.process.poll.return_value = session.process.returncode = 0
    assert isinstance(voice.subprocess.Popen, MagicMock)
    args = voice.subprocess.Popen.call_args.args[0]
    assert args[args.index('-o') + 1] == str(session.result)
    session.result.write_bytes(b'hello\nworld!\n')
    assert session.tick(3) == voice.PASTE + b'hello world!' + voice.END_PASTE
    assert session.process is None
    assert not session.wav.exists()
    assert not session.result.exists()


@pytest.mark.parametrize('key', [b'\x1b', b'\r', b'\n', b'x', b'\x03'])
def test_cancel(session: voice.Dictation, key: bytes) -> None:
    hold_space(session)
    assert session.feed(key, 1.8) == (key if key in (b'x', b'\x03') else b'')
    assert session.process is None
    assert not session.tick(3)


def test_recording_limit(session: voice.Dictation) -> None:
    hold_space(session)
    now = voice.LIMIT + 2
    assert not session.feed(b' ', now)
    assert not session.tick(now)
    assert not session.feed(b' ', now + 0.05)
    assert session.process is None
    assert not session.tick(now + 0.5)
    assert not session.feed(b' ', now + 2)
    assert session.tick(now + 3) == b' '


def test_no_audio(session: voice.Dictation) -> None:
    hold_space(session)
    session.wav.write_bytes(bytes(44))
    assert not session.tick(2)
    assert session.process is None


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
    assert session.process is None
    session.tick(2.4)
    assert not session.feed(b' ', 3.5)
    assert session.feed(b'x', 3.6) == b' x'


def test_failed_transcription_drops_partial_text(session: voice.Dictation) -> None:
    hold_space(session)
    write_audio(session.wav, b'\x01\x00' * 512)
    assert not session.tick(2)
    assert isinstance(session.process, MagicMock)
    session.process.poll.return_value = session.process.returncode = 1
    session.result.write_bytes(b'partial text')
    assert not session.tick(3)
    assert not session.result.exists()


def test_muted_input(session: voice.Dictation) -> None:
    hold_space(session)
    write_audio(session.wav, bytes(64000))
    assert not session.tick(2)
    assert session.process is None
    assert not session.wav.exists()


def test_quiet_speech_after_silence(tmp_path: Path) -> None:
    path = tmp_path / 'delayed.wav'
    write_audio(path, bytes(64000) + b'\x01\x00')
    assert voice.has_audio(path)
