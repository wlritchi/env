# Voice mode follows the active terminal

## Goal

- Claude Code voice mode records from the microphone of the machine that the user is at. This
  also applies to a background session seen through `hyperspace attach` or `claude attach`, and
  to a `claude` in a tmux pane of a remote machine.
- The remote machine gets only the microphone, only while a recording is open, and only from a
  host that the user approved. It gets no other audio control.
- A machine that does not use this keeps the recorders of Claude Code without change.
- Known gap: mosh forwards no sockets. With only a mosh connection to the user's machine, voice
  mode fails at once with a message.

Guardrails beyond the minimum in this document (for example arming, focus checks, or a check of
the push-to-talk key) are in a separate design: the guardrails spec. This design gives them one
place to act: the policy check of `mic-fwd` before it opens the microphone.

## How Claude Code records (2.1.301)

The process that draws the user interface of a session records. For a background session, this is
the session worker on the session host. It has the environment of the Claude Code daemon. An
attach only copies terminal bytes.

On Linux, Claude Code uses the first recorder that is available:

1. The native module `audio-capture.node`. It opens the ALSA `default` device through
   `libasound.so.2`. Claude Code uses it only if `/proc/asound/cards` lists a card.
2. `arecord -f S16_LE -r 16000 -c 1 -t raw -q -`, if a test run of 150 ms
   (`arecord ... /dev/null`) exits with 0 or is still running.
3. SoX `rec`, with the same format.

Each recorder writes raw 16 kHz mono signed 16-bit little-endian samples to stdout. Claude Code
stops a recorder with SIGTERM. The only check for a remote environment is `CLAUDE_CODE_REMOTE`, so
voice mode is available over SSH.

A desktop session host has a sound card, so it always uses the native module. A `PATH` shim for
`arecord` thus has no effect there. For this reason, the design needs a change in Claude Code
(part 4).

The audio module of 2.1.301 also declares `~/.cache/coder-audio/{port,token}` and a forwarded
socket, but no code uses them. If a later release reads them, `wlr-mic-record` can give the same
stream through them, and part 4 can go.

## Design

### 1. `mic-fwd` on the user's machine

`wlr-mic-fwd serve` (Python, `src/wlrenv/mic_fwd/`) is a user service. It runs on each machine
where the user sits: a systemd user service in `machines/mic-fwd.nix` on Linux, and a launchd agent
on macOS. It is off by default. A host module sets `custom.mic-fwd.enable = true`.

It listens on one socket for each approved host: `$XDG_RUNTIME_DIR/mic-fwd/HOST.sock`. As with
pass-fwd, a request on `neon.sock` can only come through an SSH connection to neon that this
machine opened, and the ssh client verified the host key of that connection. Thus the host name
comes from the local side. `wlr-mic-fwd socket HOST` prints the socket of HOST and fails for a host
that is not approved, so `sshx` does not forward to that host.

The approved hosts are `custom.mic-fwd.hosts`, a list of host names that ssh verifies the host
key for (the `hostname` of `ssh -G`). The private overlay sets it for each machine.

The protocol is a single request line, then raw samples:

```
client: RECORD 1 16000 s16le 1\n     (protocol version, rate, format, channels)
server: OK\n  then raw samples until one side closes
   or:  ERR <message>\n  and close
```

On `RECORD`, the service:

1. Refuses a second recording while one is open (`ERR busy`).
2. Asks the policy check. In this design, the check accepts each approved host. The guardrails
   spec replaces it.
3. Runs `pw-record --raw --rate 16000 --channels 1 --format s16 -` (macOS:
   `rec -q -t raw -r 16000 -e signed -b 16 -c 1 -`) and copies its stdout to the connection. The
   stream gets the name `mic-fwd: HOST`, so that the waybar `privacy` module (or the macOS
   microphone indicator) shows which host records.
4. Stops the recorder when the connection closes, when the recorder exits, or after
   `custom.mic-fwd.maxSeconds` (default 300).
5. Writes the host, the start time, and the duration to the log of the service.

The service does not open the microphone before `RECORD`, and it never plays audio.

### 2. `sshx` forwards the socket

`sshx` does the same as for pass-fwd:

- It gets the socket from `wlr-fwd mic-forward-socket HOST`, with HOST from `ssh -G`.
- It forwards it to a new remote path, `/tmp/mic-fwd.RANDOM.sock`, with `-R`.
- The remote command exports `WLR_FWD_MIC_SOCK` if the socket exists, and removes the socket at
  exit.

### 3. `wlr-fwd` selects the microphone

`wlr-fwd` records `WLR_FWD_MIC_SOCK` with the other per-connection values: in the registration
files of `wlr-tmux-attach` and `sshx`, in `describe_client`, and in the list of variables that
`tmux-setup` removes from the global environment.

| Link | Local client | Remote client (ssh) | mosh client |
| --- | --- | --- | --- |
| `mic.sock` | none (the recorder is local) | the client's `WLR_FWD_MIC_SOCK` | none |
| `mic-fwd/HOST.sock` | local `mic-fwd` socket for HOST | the client's `WLR_FWD_MIC_SOCK` | none |

`wlr-fwd mic-forward-socket HOST` works as `gpg-forward-socket`. In a plain ssh shell it prints the
`WLR_FWD_MIC_SOCK` of that connection. Otherwise it prints the `mic-fwd/HOST.sock` link, which
points at `wlr-mic-fwd socket HOST` while the selected client is local. Thus on a chained
connection, ssh opens the link for each recording, and the request goes to the machine that is
selected at that time. `mic-fwd` on the user's machine sees the intermediate machine as the host
that asks, as pass-fwd does.

`bin/ssh/wlr-mic-record` is the recorder command of Claude Code (part 4). It reads the kind of
the selected client (`$dir/kind`):

- `local`: exit 3 ("use the recorders of Claude Code"). The local recorders are the correct ones.
- `remote`: connect to `mic.sock`, send `RECORD`, and copy the samples to stdout until SIGTERM or
  the end of the stream. On `ERR`, print the message to stderr and exit 1. A Python helper,
  `wlr-mic-fwd record --socket PATH`, does the socket work.
- `none`: print "voice mode needs an sshx connection to the machine that you are at" and exit 1.

`wlr-mic-record --check` makes the same decision, but for `remote` it only checks that `mic.sock`
is a socket, and does not record.

The selection is read when a recording starts. A recording keeps its connection if the selection
changes during the recording.

### 4. ccpatch: an external recorder for voice mode

A ccpatch patch (in the ccpatch repository, which documents it) adds the environment variable
`CLAUDE_CODE_VOICE_RECORDER`. Its value is a command name (found on `PATH`) or an absolute path.
When it is set, Claude Code does this before it uses its own recorders:

- Availability check and each start of a recording: run `RECORDER --check` (timeout 2 seconds).
  - Exit 0: use the external recorder.
  - Exit 3: continue with the recorders of Claude Code, as without the variable.
  - Other: voice mode is not available. The first line of stderr is the reason that Claude Code
    shows.
- Recording: run `RECORDER` with no arguments. Read raw 16 kHz mono s16le samples from stdout.
  Stop with SIGTERM. When the process exits, the recording ends, as with `arecord`.
- The external recorder ignores silence detection, as `arecord` does.

`dotfiles/.claude/settings.json` sets `CLAUDE_CODE_VOICE_RECORDER` to `wlr-mic-record` in its
`env`. Settings apply to the daemon and to each session worker, and the service `PATH` has the
`bin/*` directories of the checkout (`docs/specs/2026-12-06-service-environment-design.md`). A
Claude Code without the patch ignores the variable.

## Steps

0. Spike: test if push-to-talk (hold Space) works through `hyperspace attach`. Claude Code probably
   finds the end of a hold from the key repeat (not verified). The repeats go through ssh, the attach, and the PTY host
   of the session, so network jitter can end a hold too early. Install `alsa-utils` on a headless
   host, enable voice mode in an attached session, and record a few long phrases. If holds end
   early, try a push-to-talk key that the terminal reports with release events (kitty keyboard
   protocol), or a toggle, before the other steps.
1. ccpatch patch (part 4), in the ccpatch repository, and a ccpatch release.
2. `mic-fwd` service, the Nix module, and `wlr-mic-fwd record`.
3. `wlr-fwd` and `sshx` changes, `wlr-mic-record`, and the settings entry.
4. The guardrails spec and its changes to the policy check, before `custom.mic-fwd.enable` is set
   on a host.

## Limits

- The selection follows terminal input with a delay (the watcher checks every 3 seconds, and Linux
  updates the input time of a terminal at most every 8 seconds). If the user types on the session
  host and then holds Space in a remote attach at once, the first recording can use the microphone
  of the session host.
- Any process of the user on the remote, and root, can use the forwarded socket while the
  connection is open, as for ssh-agent and pass-fwd. The guardrails spec limits this.
- mosh: no microphone.
- macOS as a session host: the patch also works there, because the recorder command replaces the
  CoreAudio module. macOS as the user's machine needs SoX for `mic-fwd`, and the first recording
  asks for microphone access for the launchd agent.
