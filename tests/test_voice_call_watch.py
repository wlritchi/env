import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from wlrenv import voice_call_watch as watch

SINK = 'bluez_output.headphones'
WARNING = Path('warning.oga')
ENDED = Path('ended.oga')
START = 1_800_000_000.0
SILENCE_NOTICE = 'Call ended after a long silence.'


def graph(*pids: int, sink: str = SINK) -> list[dict[str, Any]]:
    sink_props = {'media.class': 'Audio/Sink', 'node.name': sink}
    items: list[dict[str, Any]] = [
        {'id': 1, 'type': 'PipeWire:Interface:Node', 'info': {'props': sink_props}},
        {'id': 2, 'type': 'PipeWire:Interface:Metadata'},
    ]
    for pid in pids:
        client, stream = pid * 10, pid * 10 + 1
        client_props = {'application.process.id': pid}
        stream_props = {'media.class': 'Stream/Output/Audio', 'client.id': client}
        items += [
            {
                'id': client,
                'type': 'PipeWire:Interface:Client',
                'info': {'props': client_props},
            },
            {
                'id': stream,
                'type': 'PipeWire:Interface:Node',
                'info': {'props': stream_props},
            },
            {
                'id': pid * 10 + 2,
                'type': 'PipeWire:Interface:Link',
                'info': {'output-node-id': stream, 'input-node-id': 1},
            },
        ]
    return items


class Desk:
    """A set of simulated calls and the watcher that observes them."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.system = MagicMock(spec=watch.System)
        self.system.helpers.return_value = []
        self.system.audio_graph.return_value = graph()
        self.system.transcript.side_effect = self.transcript
        self.watcher = watch.Watcher(self.system, WARNING, ENDED)

    def transcript(self, worker_pid: int) -> Path:
        return self.tmp_path / f'{worker_pid}.jsonl'

    def set_calls(self, *pids: int) -> None:
        self.system.helpers.return_value = [
            watch.Helper(pid, pid + 1000, 0, START) for pid in pids
        ]
        self.system.audio_graph.return_value = graph(*pids)

    def write(self, pid: int, at: float, **entry: object) -> None:
        stamp = datetime.fromtimestamp(START + at, UTC).isoformat()
        with self.transcript(pid + 1000).open('a') as file:
            file.write(
                json.dumps({'type': 'system', 'timestamp': stamp, **entry}) + '\n'
            )

    def speak(self, pid: int, at: float) -> None:
        self.write(pid, at, subtype='voice_call_talk', content='User (voice): Hi')

    def notice(self, pid: int, at: float, content: str) -> None:
        self.write(pid, at, subtype='informational', content=content)

    def poll(self, *times: float) -> None:
        for at in times:
            self.watcher.poll(START + at)

    @property
    def played(self) -> list[Path]:
        return [call.args[0] for call in self.system.play.call_args_list]


@pytest.fixture
def desk(tmp_path: Path) -> Desk:
    return Desk(tmp_path)


def test_warns_once_after_nine_minutes(desk: Desk) -> None:
    desk.set_calls(1)
    desk.speak(1, 10)
    desk.poll(20, 549)
    assert desk.played == []
    desk.poll(550, 552, 600)
    assert desk.played == [WARNING]
    desk.system.play.assert_called_once_with(WARNING, SINK)


def test_call_without_speech_counts_from_its_start(desk: Desk) -> None:
    desk.set_calls(1)
    desk.poll(539)
    assert desk.played == []
    desk.poll(540)
    assert desk.played == [WARNING]


def test_speech_restarts_the_count(desk: Desk) -> None:
    desk.set_calls(1)
    desk.poll(0)
    desk.speak(1, 500)
    desk.poll(545, 1039)
    assert desk.played == []
    desk.poll(1040)
    assert desk.played == [WARNING]
    desk.speak(1, 1060)
    desk.poll(1062, 1599)
    assert desk.played == [WARNING]
    desk.poll(1600)
    assert desk.played == [WARNING, WARNING]


def test_speech_of_an_earlier_call_is_ignored(desk: Desk) -> None:
    desk.speak(1, -300)
    desk.notice(1, -200, SILENCE_NOTICE)
    desk.set_calls(1)
    desk.poll(539)
    assert desk.played == []
    desk.poll(540)
    assert desk.played == [WARNING]


def test_no_warning_without_a_live_call(desk: Desk) -> None:
    desk.speak(1, 0)
    desk.poll(0, 540, 600)
    assert desk.played == []
    desk.system.audio_graph.assert_not_called()


def test_no_warning_after_a_hangup(desk: Desk) -> None:
    desk.set_calls(1)
    desk.poll(0)
    desk.notice(1, 530, 'Call ended.')
    desk.set_calls()
    desk.poll(535, 541, 546, 600)
    assert desk.played == []
    assert desk.watcher.calls == {}


def test_calls_are_independent(desk: Desk) -> None:
    desk.set_calls(1, 2)
    desk.speak(1, 0)
    desk.speak(2, 300)
    desk.poll(10, 540)
    assert desk.played == [WARNING]
    desk.poll(839)
    assert desk.played == [WARNING]
    desk.poll(840)
    assert desk.played == [WARNING, WARNING]


@pytest.mark.parametrize(
    'content',
    [
        SILENCE_NOTICE,
        'Call ended. The audio connection was lost. Run /voice call to retry.',
    ],
)
def test_lost_call_plays_the_end_sound_once(desk: Desk, content: str) -> None:
    desk.set_calls(1)
    desk.poll(0)
    desk.notice(1, 100, content)
    desk.poll(100)
    desk.set_calls()
    desk.poll(102, 108)
    assert desk.played == []
    desk.poll(109, 120)
    assert desk.played == [ENDED]


def test_late_end_notice_is_found(desk: Desk) -> None:
    desk.set_calls(1)
    desk.poll(0)
    desk.set_calls()
    desk.poll(100)
    desk.notice(1, 101, SILENCE_NOTICE)
    desk.poll(107)
    assert desk.played == [ENDED]


def test_missing_output_is_silent(desk: Desk) -> None:
    desk.set_calls(1)
    desk.poll(0)
    desk.system.audio_graph.return_value = graph(sink='speakers')
    desk.poll(540)
    assert desk.played == []


def test_said_at_wins_over_the_write_time() -> None:
    entry = {
        'type': 'system',
        'subtype': 'voice_call_talk',
        'timestamp': '2026-12-28T10:17:37.886Z',
        'origin': {'kind': 'voice-call', 'saidAt': '2026-12-28T10:17:21.083Z'},
    }
    events = watch.parse_events([json.dumps(entry).encode()], 0)
    assert events.last_speech == watch.parse_time('2026-12-28T10:17:21.083Z')


def test_quoted_notice_is_not_an_end() -> None:
    entry = {
        'type': 'user',
        'timestamp': '2026-12-28T10:17:37.886Z',
        'content': SILENCE_NOTICE,
    }
    lines = [json.dumps(entry).encode(), b'{"broken": "Call ended']
    assert watch.parse_events(lines, 0) == watch.Events()


def test_transcript_keeps_a_partial_line(tmp_path: Path) -> None:
    path = tmp_path / 'session.jsonl'
    path.write_bytes(b'one\ntw')
    transcript = watch.Transcript(path)
    assert transcript.new_lines() == [b'one']
    path.write_bytes(b'one\ntwo\n')
    assert transcript.new_lines() == [b'two']
    assert transcript.new_lines() == []


def test_call_sink_follows_the_process() -> None:
    assert watch.call_sink(graph(1), 1) == SINK
    assert watch.call_sink(graph(1), 2) is None


def test_system_finds_the_helper_and_transcript(tmp_path: Path) -> None:
    proc = tmp_path / 'proc'
    ticks = 5 * os.sysconf('SC_CLK_TCK')
    for pid, arguments in (('7', b'claude\0--voice-call-helper\0'), ('8', b'claude\0')):
        (proc / pid).mkdir(parents=True)
        (proc / pid / 'cmdline').write_bytes(arguments)
        (proc / pid / 'stat').write_text(f'{pid} (a) b) S 42 {"0 " * 17}{ticks} 0')
    (proc / 'stat').write_text('cpu 1 2\nbtime 1000\n')
    project = tmp_path / 'claude/projects/-work'
    project.mkdir(parents=True)
    (project / 'abc.jsonl').touch()
    (tmp_path / 'claude/sessions').mkdir()
    (tmp_path / 'claude/sessions/42.json').write_text('{"sessionId": "abc"}')
    system = watch.System(tmp_path / 'claude', proc)
    (helper,) = system.helpers()
    assert (helper.pid, helper.worker_pid) == (7, 42)
    assert helper.started == 1005
    assert system.transcript(42) == project / 'abc.jsonl'
    assert system.transcript(43) is None
