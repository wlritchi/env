#!/usr/bin/env python3
"""Play a sound before Claude Code ends a silent voice call, and when it does.

The voice service ends a call about 10 minutes after the last speech, with no
audio cue. This service watches the calls of all sessions and plays the sounds
in the audio output of the call. It uses internal formats of Claude Code
(tested with 2.1.358): the helper process, the session file and the transcript.

Requires pw-dump and pw-play. Use only the standard library: the systemd service
runs this file with a plain python3.
"""

import argparse
import json
import logging
import os
import shutil
import subprocess
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

HELPER_FLAG = '--voice-call-helper'
CLAUDE_DIR = Path.home() / '.claude'
PROC = Path('/proc')
LOST_CALL_NOTICES = (
    'Call ended after a long silence.',
    'Call ended. The audio connection was lost.',
    'Call ended. The call was lost.',
)
WARN_AFTER = 9 * 60.0
IDLE_POLL = 5.0
CALL_POLL = 2.0
SINK_REFRESH = 30.0
# The end notice can come after the helper exits.
END_GRACE = 10.0
# WirePlumber changes the profile of Bluetooth headphones 4 seconds after a call
# releases the microphone. A sound during the change is lost.
END_SOUND_DELAY = 7.0

log = logging.getLogger('voice-call-watch')


@dataclass(frozen=True)
class Helper:
    pid: int
    worker_pid: int
    start_ticks: int
    # Clock corrections move this value for the same process.
    started: float = field(compare=False)


@dataclass
class Events:
    last_speech: float | None = None
    lost: bool = False


def parse_time(value: object) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        return None


def parse_events(lines: Iterable[bytes], since: float) -> Events:
    """Find the last speech and lost-call notices that are not older than `since`."""
    events = Events()
    for line in lines:
        if b'voice_call_talk' not in line and b'Call ended' not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get('type') != 'system':
            continue
        written = parse_time(entry.get('timestamp'))
        if written is None or written < since:
            continue
        subtype = entry.get('subtype')
        if subtype == 'voice_call_talk':
            origin = entry.get('origin')
            # A line can be written many seconds after the speech.
            said = (
                parse_time(origin.get('saidAt')) if isinstance(origin, dict) else None
            )
            events.last_speech = max(events.last_speech or 0.0, said or written)
        elif subtype == 'informational':
            content = entry.get('content')
            if isinstance(content, str) and content.startswith(LOST_CALL_NOTICES):
                events.lost = True
    return events


@dataclass
class Transcript:
    path: Path
    offset: int = 0

    def new_lines(self) -> list[bytes]:
        """Return the complete lines added since the last call."""
        try:
            with self.path.open('rb') as file:
                file.seek(self.offset)
                data = file.read()
        except OSError:
            return []
        complete = data[: data.rfind(b'\n') + 1]
        self.offset += len(complete)
        return complete.splitlines()


@dataclass
class Call:
    helper: Helper
    last_speech: float = field(init=False)
    warned: bool = False
    lost: bool = False
    ended: float | None = None
    transcript: Transcript | None = None
    sink: str | None = None
    sink_checked: float = 0.0

    def __post_init__(self) -> None:
        self.last_speech = self.helper.started

    def update(self, events: Events) -> None:
        if events.last_speech is not None and events.last_speech > self.last_speech:
            self.last_speech = events.last_speech
            self.warned = False
        self.lost = self.lost or events.lost

    def warning_due(self, now: float, warn_after: float) -> bool:
        return (
            self.ended is None
            and not self.lost
            and not self.warned
            and now - self.last_speech >= warn_after
        )


class System:
    """Read processes, session files and the audio graph, and play sounds."""

    def __init__(self, claude_dir: Path = CLAUDE_DIR, proc: Path = PROC) -> None:
        self.claude_dir = claude_dir
        self.proc = proc

    def helpers(self) -> list[Helper]:
        found: list[Helper] = []
        for cmdline in self.proc.glob('[0-9]*/cmdline'):
            try:
                if HELPER_FLAG.encode() not in cmdline.read_bytes().split(b'\0')[1:]:
                    continue
                # The command name can contain spaces, but ends at the last ')'.
                stat = (cmdline.parent / 'stat').read_text().rpartition(')')[2].split()
                boot = self.boot_time()
            except OSError:
                continue
            ticks = int(stat[19])
            started = boot + ticks / os.sysconf('SC_CLK_TCK')
            found.append(Helper(int(cmdline.parent.name), int(stat[1]), ticks, started))
        return found

    def boot_time(self) -> int:
        for line in (self.proc / 'stat').read_text().splitlines():
            if line.startswith('btime '):
                return int(line.split()[1])
        raise OSError('no btime in /proc/stat')

    def transcript(self, worker_pid: int) -> Path | None:
        try:
            session = json.loads(
                (self.claude_dir / 'sessions' / f'{worker_pid}.json').read_bytes()
            )
            session_id = session['sessionId']
        except (OSError, ValueError, KeyError, TypeError):
            return None
        paths = list(self.claude_dir.glob(f'projects/*/{session_id}.jsonl'))
        return max(paths, key=lambda path: path.stat().st_mtime, default=None)

    def audio_graph(self) -> list[dict[str, Any]]:
        try:
            result = subprocess.run(
                ['pw-dump'],  # noqa: S607
                capture_output=True,
                check=True,
                timeout=10,
            )
            return json.loads(result.stdout)
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            log.warning('cannot read the audio graph: %s', error)
            return []

    def play(self, sound: Path, sink: str) -> None:
        # Without these properties, a missing sink sends the sound to the
        # default output, which can be the laptop speakers.
        properties = '{ node.dont-fallback = true, node.dont-reconnect = true }'
        command = ['pw-play', '--target', sink, '-P', properties, str(sound)]
        try:
            subprocess.run(  # noqa: S603
                command, check=True, capture_output=True, timeout=15
            )
        except (OSError, subprocess.SubprocessError) as error:
            log.warning('cannot play %s: %s', sound.name, error)


def sink_names(graph: list[dict[str, Any]]) -> dict[int, str]:
    names: dict[int, str] = {}
    for item in graph:
        props = (item.get('info') or {}).get('props') or {}
        if props.get('media.class') == 'Audio/Sink' and 'node.name' in props:
            names[item['id']] = props['node.name']
    return names


def call_sink(graph: list[dict[str, Any]], pid: int) -> str | None:
    """Return the sink that plays the audio of the process `pid`."""
    clients: set[int] = set()
    for item in graph:
        props = (item.get('info') or {}).get('props') or {}
        if item.get('type') == 'PipeWire:Interface:Client' and (
            str(props.get('application.process.id')) == str(pid)
        ):
            clients.add(item['id'])
    streams: set[int] = set()
    for item in graph:
        props = (item.get('info') or {}).get('props') or {}
        if (
            props.get('media.class') == 'Stream/Output/Audio'
            and props.get('client.id') in clients
        ):
            streams.add(item['id'])
    sinks = sink_names(graph)
    for item in graph:
        info = item.get('info') or {}
        if (
            item.get('type') == 'PipeWire:Interface:Link'
            and info.get('output-node-id') in streams
            and info.get('input-node-id') in sinks
        ):
            return sinks[info['input-node-id']]
    return None


class Watcher:
    def __init__(
        self,
        system: System,
        warning_sound: Path,
        ended_sound: Path,
        warn_after: float = WARN_AFTER,
    ) -> None:
        self.system = system
        self.warning_sound = warning_sound
        self.ended_sound = ended_sound
        self.warn_after = warn_after
        self.calls: dict[int, Call] = {}

    def poll(self, now: float) -> None:
        helpers = {helper.pid: helper for helper in self.system.helpers()}
        for pid, helper in helpers.items():
            known = self.calls.get(pid)
            if known is None or known.helper != helper:
                log.info('call started: helper %d', pid)
                self.calls[pid] = Call(helper)
        for pid, call in list(self.calls.items()):
            if pid not in helpers and call.ended is None:
                call.ended = now
            self.read_transcript(call)
            if call.ended is None:
                self.check_live(call, now)
            else:
                self.check_ended(call, now)

    def read_transcript(self, call: Call) -> None:
        # The session file goes away with the worker, so keep the last path.
        path = self.system.transcript(call.helper.worker_pid)
        if path is not None and (
            call.transcript is None or call.transcript.path != path
        ):
            call.transcript = Transcript(path)
        if call.transcript is not None:
            lines = call.transcript.new_lines()
            call.update(parse_events(lines, call.helper.started))

    def check_live(self, call: Call, now: float) -> None:
        due = call.warning_due(now, self.warn_after)
        if due or now - call.sink_checked >= SINK_REFRESH:
            call.sink_checked = now
            sink = call_sink(self.system.audio_graph(), call.helper.pid)
            call.sink = sink or call.sink
        if due:
            call.warned = True
            silence = now - call.last_speech
            log.info('helper %d: %.0f s of silence', call.helper.pid, silence)
            self.play(self.warning_sound, call.sink)

    def check_ended(self, call: Call, now: float) -> None:
        assert call.ended is not None
        if call.lost and now - call.ended >= END_SOUND_DELAY:
            log.info('helper %d: call lost', call.helper.pid)
            self.play(self.ended_sound, call.sink)
            del self.calls[call.helper.pid]
        elif now - call.ended >= END_GRACE:
            log.info('helper %d: call ended', call.helper.pid)
            del self.calls[call.helper.pid]

    def play(self, sound: Path, sink: str | None) -> None:
        if sink is None or sink not in sink_names(self.system.audio_graph()).values():
            log.warning('no sound: the output of the call (%s) is not available', sink)
            return
        self.system.play(sound, sink)

    def run(
        self,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        while True:
            self.poll(clock())
            sleep(CALL_POLL if self.calls else IDLE_POLL)


def main() -> None:
    parser = argparse.ArgumentParser(
        description='Play a sound before a silent Claude Code voice call ends'
    )
    parser.add_argument('--warning-sound', type=Path, required=True)
    parser.add_argument('--ended-sound', type=Path, required=True)
    parser.add_argument(
        '--warn-after',
        type=float,
        default=WARN_AFTER,
        metavar='SECONDS',
        help='silence before the warning (default: %(default).0f)',
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    for command in ('pw-dump', 'pw-play'):
        if shutil.which(command) is None:
            parser.error(f'{command} is not on PATH')
    Watcher(System(), args.warning_sound, args.ended_sound, args.warn_after).run()


if __name__ == '__main__':
    main()
