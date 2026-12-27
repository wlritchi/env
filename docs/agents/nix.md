# Nix, Home Manager and macOS

## Packages and builds

`flake.nix` defines `homeConfigurations.default` using impure evaluation for
`NIX_SYSTEM`, `NIX_HOSTNAME` and `USER`. Declare shared packages in
`machines/common.nix`, local derivations in `machines/pkgs/` and OS-specific
packages in `machines/linux.nix` or `machines/darwin.nix`. The flake loads
`machines/hosts/{hostname}.nix` if present. Manage kubectl plugins via krew2nix.

- Apply changes with `wlr-nix-rebuild`. It exports `NIX_HOSTNAME` and passes
  `--impure`. Use `wlr-nix-hm SUBCOMMAND [ARG]...` for other Home Manager
  commands. Both use `lib/nix-flake.bash`. Override `NIX_SYSTEM` for
  cross-platform QA.
- Override an input once with
  `wlr-nix-rebuild --override-input ccpatch git+file:///home/me/ccpatch`.
  Persist overrides in `~/.config/wlrenv/nix-input-overrides`, one
  `INPUT=FLAKEREF` per line. Prefer `git+file://` over `path:` so
  `.gitignore` and fsmonitor work.
- `wlr-update-locks` updates `flake.lock`, other lockfiles and exact uv tool
  pins in `machines/uv-tools.nix`. Use `NAME==X.Y.Z` or
  `git+https://github.com/OWNER/REPO@PREFIXX.Y.Z`. `uv tool install` never
  upgrades within a range. Check [Hyperspace and Subspace](sessions.md) for
  their separate release tags and [CLI configuration](cli.md) for ccpatch.

## macOS

`wlr-nix-rebuild` also runs nix-darwin (`darwin-rebuild`) for system settings
in `machines/darwin-system.nix`. Prefer nixpkgs for reproducibility and rollback.
Reserve Homebrew casks for self-updating apps (e.g. Docker) and apps missing
from nixpkgs.

The local tap `homebrew-tap/Casks/` is registered as `wlritchi/wlrenv`.
List a cask as `wlritchi/wlrenv/NAME` and add it to `nix-homebrew.trust.casks`.
Update `version` and `sha256` (`curl -L URL | sha256sum`).
`onActivation.upgrade` installs pinned tap versions. Casks with
`auto_updates true` need `greedy = true`.
