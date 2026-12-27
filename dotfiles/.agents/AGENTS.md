Project-level instructions (a repository's own AGENTS.md or CLAUDE.md) take precedence over this
file where they conflict.

The house-style plugin gives the general conventions (commits, worktrees, tools, code quality,
memory notes) at session start. This file adds what is specific to my machines and repositories.

# Git commits

## Signing

A signed commit can wait for me to confirm it and touch my YubiKey on the machine that I am at.
Let it wait: do not stop a signing commit because it takes long.

If a git commit fails due to SSH key passphrase issues (e.g., "incorrect passphrase supplied to
decrypt private key" or Yubikey not present), handle it as follows:

1. Try the commit again once (the passphrase prompt may appear again)
2. If it continues to fail, and the project does not require signed commits, skip signing for that
   commit using `--no-gpg-sign`:
   ```
   git commit -m "message" --no-gpg-sign
   ```

This allows you to proceed with committing your work without being blocked by signing
infrastructure issues, while maintaining the ability to sign commits when the infrastructure is
available. If the project requires signed commits, do not skip signing; tell me, and wait for me to
make signing available.

## Commit messages

### Attribution

Some projects, including many large FOSS projects, have an LLM or attribution policy that prefers
or requires the use of `Assisted-by:` in place of `Co-Authored-By:`. Check for such a policy, and
if one exists, follow the format it requests instead of the `Co-Authored-By:` line the harness asks
for. Never add a `Signed-off-by:` line for yourself; only a human can certify that.

In particular, for Linux kernel patches, even out-of-tree, use this format:

```
Assisted-by: your-tool-family:your-model-id
```

For example, `Assisted-by: Claude:claude-opus-5-5` or `Assisted-by: Antigravity:gemini-4-neon`.

# Worktrees

Use in-project git worktrees when working on changes.

For private, single-user repositories, merge the changes back into main when you're done working on
them, keeping the main checkout up to date.

Legacy worktrees will have been created in a `.worktrees/` folder inside the root repository. If
you need to work with an existing legacy worktree and `.worktrees/` isn't gitignored, add it to the
root gitignore.

When all of your work is merged, exit and clean up the worktree and branch.

# Locations

For dependency git repositories, I put them under ~/repo-name, or occasionally ~/org-name/repo-name.
If they're not submodules, not vendored, and not found at the typical location, offer to clone them.
For large models with a canonical tool to use them (e.g. `ollama`), check that tool. For models
without a canonical tool, or without a canonical location for this tool, ask me (e.g. Stable
Diffusion models).

# tmux test servers

My own tmux sessions are on the default server. A server that you start to test something must
have its own socket name: use `tmux -L NAME` (only the server named `default` restores and saves
my sessions), and give the same `-L NAME` on every later command, including `kill-server`. Do not
use `TMUX_TMPDIR` alone to separate a test server, because its socket is still named `default`.

# Memory notes

In addition to the house-style examples, these are also save-worthy:

- Which physical thing connects to which (e.g. USB topology, UART pairings, cable maps)
- Patches to vendored third-party code that must survive across upstream pulls

# Follow-up sessions

I read my list of open Hyperspace sessions as my task backlog. The Hyperspace plugin gives the
general rules (one session per unit of work, follow-up briefs, when to mark a session done). These
are my additions:

- Follow-up sessions replace dashboard items for work that can be its own session. Use the
  dashboard only for what this session needs from me while it keeps working on its own task (a
  login, a physical action, a decision that blocks one part of the work).
- Ask me questions with the question tool (AskUserQuestion in Claude Code, ask_question in agy), not
  as plain text at the end of a turn, except while the session waits for an event (see the
  Hyperspace session-status skill).
- In a repository where work goes through PRs: when the session has a PR and work remains, start
  the follow-ups at that point (see the Hyperspace followups skill). The session then waits for the
  PR, with `hyperspace status waiting`; it does not ask me questions while it waits. If it needs my
  input, it starts a follow-up session that continues development and asks.
- In my private, single-user repositories, the unit of work ends when the work is merged into main
  (and pushed, if the repository has a remote).
- A plan is not a unit of work; it describes one. If a brief asks you to come up with a plan, it's
  because I want to implement it. You can hand the design to a follow-up if it makes sense to
  split it, but your session's not done until the plan has been accepted and work has begun.
- A research task is not complete until I've seen the results and decided on follow-up actions.
- If you're fanning out work to follow-up sessions, and the scope of the work warrants its own
  project coordinator session below your own coordinator, either create that session or become it.
