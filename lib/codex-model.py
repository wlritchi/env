"""Report the active Codex model to the agent. Requires only Python's stdlib."""

import fcntl
import hashlib
import json
import os
import sys
from pathlib import Path


def display_name(home: Path, model: str) -> str:
    try:
        catalog = json.loads((home / 'models_cache.json').read_bytes())
        for entry in catalog['models']:
            if entry['slug'] == model:
                return entry.get('display_name') or model
    except (OSError, ValueError, KeyError, TypeError):
        # Custom providers and offline sessions may have no usable catalog.
        pass
    return model


def main() -> None:
    event = json.load(sys.stdin)
    model = event.get('model')
    if not model:
        return
    kind = event['hook_event_name']
    home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
    cache = home / 'cache/wlrenv-model'
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    # A subagent can share the parent's session ID. Keep their models separate.
    key = json.dumps([event['session_id'], event.get('agent_id')])
    path = cache / hashlib.sha256(key.encode()).hexdigest()
    with path.open('a+') as state:
        # Multiple tools can finish concurrently.
        fcntl.flock(state, fcntl.LOCK_EX)
        state.seek(0)
        if state.read() == model and kind not in ('SessionStart', 'SubagentStart'):
            return
        name = display_name(home, model)
        context = f'Current Codex model: {name} (model ID: {model}).'
        output = {'hookEventName': kind, 'additionalContext': context}
        json.dump({'hookSpecificOutput': output}, sys.stdout)
        state.truncate(0)
        state.write(model)
        state.flush()


if __name__ == '__main__':
    main()
