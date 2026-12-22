# Finishing work in a worktree (Claude Code)

Claude Code's worktree guard refuses commands whose working directory is the shared checkout while
the session is isolated in a worktree. Do not `cd` to the main checkout to merge from a worktree
session, and do not work around the guard (for example with `git -C`). Leave the worktree with
ExitWorktree first. This applies even though the ExitWorktree tool says to use it only when the user
asks: I ask for it here, at the end of the work.

The guard also refuses a git command that it cannot prove stays in the worktree, such as
`cd DIR && git commit ... <<EOF`. Run git as plain, separate commands from the worktree, and put a
long commit message in a file for `git commit -F FILE`.

## Repositories that merge directly to main

Most of my personal repositories have no PRs. When the work is done:

1. In the worktree, commit everything. If main moved since you branched, rebase the branch onto main
   (or merge main into it) there, and run the tests again.
2. Call ExitWorktree with `action: "keep"`. The session returns to the main checkout. Do not use
   `"remove"` yet: it deletes the branch before main has the commits, or refuses to.
3. In the main checkout, bring main up to date: `git merge --ff-only BRANCH`. If main moved again
   after step 1, a plain `git merge BRANCH` is also acceptable. Do not stash, reset, or discard
   changes that I have in the main checkout; if they block the merge, ask me.
4. Push main, if the repository has a remote.
5. Clean up: `git worktree remove .claude/worktrees/NAME`, then `git branch -d BRANCH`. Use `-d`,
   not `-D`, so that git refuses if the branch is not merged.

## Repositories that use PRs

1. Push the branch and open the PR from the worktree. Stay in the worktree while the PR is open,
   because review fixes go there.
2. After the PR merges, call ExitWorktree with `action: "keep"`, and pull main in the main checkout.
3. Clean up: `git worktree remove .claude/worktrees/NAME`. A squash or rebase merge leaves the
   branch unmerged in git's view, so `git branch -d` refuses. Delete it with `git branch -D` only
   after `gh pr view` (or the forge's equivalent) shows the PR as merged.

## When ExitWorktree cannot help

ExitWorktree acts only on a worktree that EnterWorktree made or entered in this session. If it
reports that no worktree session is active, and the guard still refuses commands in the main
checkout (for example, the session started inside the worktree), do not merge. Tell me the branch is
ready, and give me the commands to run.
