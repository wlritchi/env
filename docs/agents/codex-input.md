# Codex keyboard and voice input on Linux

## Wrapper selection

Bash and Xonsh aliases for `codex` and `hyperspace attach` use
`bin/shims/codex-voice-shim`. It sets `HYPERSPACE_CODEX_BIN` only for attach
when a real codex is on PATH. Keep the [launcher](sessions.md) and global
config on plain codex so a missing harness stays unavailable.

Direct SSH sessions and machines without a PipeWire socket use keyboard-only
`wlr-codex-input` unless `PIPEWIRE_REMOTE` is set. Remote Hyperspace SSH
attach bypasses aliases. `env.bash` selects keyboard-only input for the login
shell's `hyperspace attach --no-remote` command.

## Input and job control

- Type `\` then Enter for a newline. Both wrappers send Backspace and Ctrl-J
  for this sequence outside bracketed pastes.
- Opt into local dictation with `wlr-codex-voice`. Hold Space to record using
  the default PipeWire input on the wrapper's machine. Release to paste an
  editable draft or press Esc to cancel. Taps without key repeat discard audio.
- Run Codex in its own foreground process group. The wrapper suspends when
  Codex stops so Ctrl-Z returns to the Hyperspace list or suspends a
  standalone session.
- Direct Foot with Codex (`CSI >7u`) sends plain spaces followed by
  `ESC [32;1:3u` on release. Test split and batched reads, plus tmux without
  key-up. See [voice tests](../../tests/test_codex_voice.py) and
  [shim tests](../../tests/test_codex_voice_shim.py).

`machines/pkgs/codex-voice.nix` pins transcribe.cpp and Cohere Transcribe 2
Nano Q8_0. `src/wlrenv/codex_voice.py` transcribes locally on release using
`transcribe-cli -o`.
