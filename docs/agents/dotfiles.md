# Dotfiles, patches and live edits

## Choose a layer

- Place files that should exist everywhere in `dotfiles/`. For files that should
  exist only on specific machines, use `dotfiles/host/$HOSTNAME/` or
  `dotfiles/uname/$(uname)/`. This works for symlinks too. Host wins over uname,
  then global. Within each scope `~/.wlrenv-private/dotfiles/` shadows public.
- To change the content of an included file, use `patches/`. Apply
  `patches/global/`, `patches/uname/$(uname)/` and `patches/host/$HOSTNAME/` in
  order. For a public base, apply all public patches before private patches.
  A private base takes only private patches. The private overlay often uses
  `global` because it cannot edit the public base directly.
- Inspect the actual base, alias target and patch layers with
  `wlr-sync-dotfiles --resolve [PATH...]`. Keep resolution logic in this script.
  Relative links within `dotfiles/` such as `dotfiles/.claude/CLAUDE.md` →
  `../.agents/AGENTS.md` inherit the target's base resolution and patches.
  An alias shares the target's render unless it has its own patches.

## Sync and reconcile

`wlr-sync-dotfiles` links files into `$HOME`. For patched files it renders
`rendered/$path` in the public or private repository and saves a pristine
`rendered/$path.reference`. If an application edits the render, sync shows the
diff against the reference and asks before overwriting.

Use `wlr-reconcile-dotfiles --check` to report drift, including detached regular
files. Interactive `wlr-reconcile-dotfiles` runs pre-commit hooks on live content
using a borrowed tracked base file, journaled and locked under
`~/.local/state/wlrenv/reconcile-borrow/`. It walks hunks like `git add -p`,
assigns them to public or private base or patch layers, renders and links again,
then offers to commit. See `src/wlrenv/reconcile_dotfiles.py` and the
[reconciliation spec](../specs/2026-10-03-dotfile-drift-reconciliation.md).
[Updates](updates.md) reconcile before pulling and rebase local commits onto upstream.

## Git hooks

- `verify-patches` (`bin/meta/wlr-verify-patches`) uses `--resolve` to render
  every patched file for every host and uname across both repositories. Pin
  the OS in `patches/host/$HOSTNAME/.uname` (e.g. `Linux`) to skip impossible
  combinations. Unpinned hosts check every uname.
- `sync-dotfiles` (`bin/meta/wlr-sync-dotfiles-hook`) runs on `post-commit`, `post-merge`,
  `post-rewrite` and `post-checkout` in the main checkout. It skips linked worktrees, other
  clones and mid-rebase commits. It updates base files, dangling links,
  identical-content targets and unedited renders, removing obsolete renders.
  It cannot prompt. If a render has drifted or a link points to an
  external file with different content, the hook fails and asks you to run
  `wlr-sync-dotfiles` by hand.
- Run `prek install` after changing `default_install_hook_types`.
