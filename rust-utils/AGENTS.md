# Rust utilities and toolchains

See the [Rust utilities README](README.md) for the standalone
tools in `rust-utils/`. Develop inside the Rust devShell. Run
`nix develop --impure ~/.wlrenv#rust`, then `cargo build` in the crate.
Cargo pre-commit hooks (`bin/cargo-pre-commit-wrapper.sh`) use the same shell,
GC-rooted at `~/.local/state/wlrenv/rust-dev-shell`.

[Nix](../docs/agents/nix.md) derivations in `machines/pkgs/` build the utilities.
`wlr-update` installs them to `~/.nix-profile/bin/` via `hooks/post-upgrade`
and `wlr-nix-rebuild`. See [Git verification](../docs/agents/ssh.md) before changing the
names of binaries in `rust-utils/git-verify-cache`.

Nix rustup patches toolchains with unrooted store paths. Garbage collection
can then break linking. `hooks/post-upgrade` runs `bin/meta/wlr-rustup-gcroots`
to root those paths in `~/.local/state/wlrenv/rustup-gcroots/`, update linker
wrappers and report broken toolchains. Use `--check` to report only.
