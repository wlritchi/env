# Git fast-forward: keep registered repositories at the latest upstream

## Goal

- For each repository that `git maintenance` knows (`maintenance.repo`), the remote-tracking
  branches follow the remote when the change is a fast-forward.
- Local branches with an upstream follow it when the change is a fast-forward.
- A worktree (the main one or a linked one) that has such a branch checked out also moves, if it
  is clean.
- Agents that start a worktree from `origin/main` (the Claude Code default) or from `main` start
  from the latest upstream.
- It works the same on Linux and macOS, and it never asks for input.

## Problems now

- The `prefetch` task of `git maintenance` fetches into `refs/prefetch/` and does not move the
  remote-tracking branches. `git maintenance` has no custom tasks.
- Git writes its own scheduler entries, with the absolute path of git (a Nix store path), so we do
  not change them (see `bin/meta/wlr-repair-git-maintenance`).

## Design

### Schedule

`machines/git-fastforward.nix` (on by default; `custom.git-fastforward.enable = false` turns it
off) runs `bin/meta/wlr-git-fastforward-service` every hour: a systemd user timer on Linux, a
launchd agent on macOS. The unit and the agent name no Nix store path. The service script sets up
the same clean environment as the `wlr-update` service (`bin/meta/wlr-service-exec`), then runs
`wlr-git-fastforward` (`src/wlrenv/git_fastforward.py`).

`wlr-git-fastforward [--dry-run] [--verbose] [REPO...]` does the same by hand. With no `REPO`, it
reads `maintenance.repo` from the system and global git config, as `git for-each-repo` does. A
lock (`~/.local/state/wlrenv/git-fastforward.lock`) lets one run at a time; a second run stops.

### Repositories that it skips

- `~/.wlrenv` and `~/.wlrenv-private` (also `$WLR_ENV_PATH` and `$PRIVATE_ENV_PATH`), and their
  linked worktrees, compared by git common directory. `wlr-update` updates these repositories, and
  moves them only to a commit with a trusted signature. Their checkouts are on `PATH`, and their
  `post-merge` hook syncs dotfiles, so a second way to move them is not safe.
- A repository with `wlrenv.autoFastForward = false` in its config.
- A path that is not a git repository (for example, a removed clone).

If `~/.wlrenv`, `~/.wlrenv-private`, `$WLR_ENV_PATH`, or `$PRIVATE_ENV_PATH` is a directory but git
cannot give its common directory, the run stops and changes nothing, because it cannot exclude the
linked worktrees of that repository.

### Step 1: remote-tracking branches

For each remote (except a remote with `remote.NAME.skipFetchAll = true`):

```
git fetch --porcelain --no-write-fetch-head --no-auto-maintenance REMOTE REFSPEC...
```

The refspecs are the configured `remote.NAME.fetch` refspecs, without the leading `+`, and only
those with a destination under `refs/remotes/`. Without `+`, git refuses a change that is not a
fast-forward (shown as `!`) and still applies the other changes. The job does not prune, because a
deleted branch is not a fast-forward. A refused ref stays where it is until the user fetches.

The fetch never asks for credentials:

- `GIT_TERMINAL_PROMPT=0` and `GIT_ASKPASS=true`. Credential helpers (for example `gh`) still
  work.
- `SSH_AUTH_SOCK`, `SSH_ASKPASS`, and `SSH_ASKPASS_REQUIRE` are removed, and
  `GIT_SSH_COMMAND='ssh -o BatchMode=yes -o IdentityAgent=none -o PubkeyAuthentication=no ...'`.
  The SSH keys need a YubiKey touch or a confirmation, so an SSH remote fails without a prompt,
  and the job logs it.
- Slow transfers stop (`GIT_HTTP_LOW_SPEED_*`, and a time limit on each fetch).

### Step 2: branches that are not checked out

For each local branch with an upstream that is a fast-forward of the branch:

```
git fetch --no-tags --no-write-fetch-head --no-auto-maintenance . UPSTREAM:refs/heads/BRANCH
```

Git does this only as a fast-forward, with a compare-and-swap on the old value. Git also refuses
it if the branch is checked out in a worktree, including a branch under a stopped rebase or bisect
(the worktree then shows a detached HEAD). The job does not have to find these cases itself.

### Step 3: branches that are checked out

For a branch that is checked out in a worktree, the job moves the worktree if:

- the worktree directory exists,
- no merge, rebase, cherry-pick, revert, or bisect is in progress, and
- no tracked file has staged or unstaged changes (untracked files are permitted).

Then it runs `git -C WORKTREE merge --ff-only --no-autostash UPSTREAM`. Git refuses if the
change would overwrite an untracked file.

### No hooks

Each git command of the job runs with `core.hooksPath=/dev/null`, so no hook runs: not
`post-merge`, and not `reference-transaction` on each ref update. After a fetch, a hook can come
from the remote (a tracked `core.hooksPath`, or a pre-commit config with a `post-merge` stage), and
no user sees the run. A repository that needs its `post-merge` hook after an update must be pulled
by hand.

The checks use `-c core.fsmonitor=false` and `GIT_OPTIONAL_LOCKS=0`, so that the job does not
start an fsmonitor daemon in each worktree and does not lock the index that another process uses.

### Output

The job prints each ref that it moves, each refused ref, and each failure. With `--verbose`, it
also prints the branches that it skips and why. It exits with 0 after failures in a repository
(for example, an SSH remote), so that the unit does not show as failed each hour; it exits with 1
only if it cannot run. On Linux the output goes to the journal
(`journalctl --user -u wlr-git-fastforward`); on macOS it goes to
`~/Library/Logs/wlr-git-fastforward.log`.

## Related change: `wlr-update` moves `origin/main` only after the signature check

`wlr-update` fetched with the configured refspec, which moved `refs/remotes/origin/main` before the
signature check. After a check that failed, `origin/main` pointed at a commit without a trusted
signature, and an agent worktree made from `origin/main` started on it.

Now `wlr-update` fetches into a holding ref:

```
git fetch --refmap= REMOTE +refs/heads/main:refs/wlr-update/REMOTE/main
```

`--refmap=` stops git from also moving `refs/remotes/REMOTE/main`. `wlr-update` moves
`refs/remotes/REMOTE/main` to the fetched commit only if the signature check passes, or if the
commit is already in the history of the checkout. The other remote-tracking branches of these
repositories move only when the user fetches.

## Not in scope

- The `prefetch` task of `git maintenance` still runs. To stop the second fetch of each remote,
  set `maintenance.prefetch.enabled = false`.
- Pruning of deleted remote branches, and branches that diverge from their upstream.
