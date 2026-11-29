# Shared setup for scripts that start or attach to tmux
# (see docs/specs/2026-11-29-agent-selection-design.md).
#
# Source this file, then:
#   wlr_find_tmux             print the path of tmux; fails if there is none
#   "${wlr_tmux_clean_env[@]}" COMMAND...
#                             run COMMAND without the per-connection variables, so that a
#                             tmux server that COMMAND starts gets a clean global environment

wlr_find_tmux() {
    local candidate
    if command -v tmux 2>/dev/null; then
        return 0
    fi
    # The remote command of sshen and moshen runs with the PATH of sshd, which does not have
    # the Nix profile.
    for candidate in \
        "$HOME/.nix-profile/bin/tmux" \
        "/etc/profiles/per-user/${USER:-$(id -un)}/bin/tmux" \
        /opt/homebrew/bin/tmux \
        /usr/local/bin/tmux \
        /usr/bin/tmux; do
        if [ -x "$candidate" ]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    return 1
}

wlr_tmux_clean_env=(
    env
    -u SSH_CONNECTION
    -u SSH_CLIENT
    -u SSH_TTY
    -u SSH_AUTH_SOCK
    -u SSH_AGENT_PID
    -u SSH_SK_HELPER
    -u PASSWORD_STORE_GPG_OPTS
    -u WLR_FWD_GPG_SOCK
    -u WLR_FWD_KIND
    -u GIT_CONFIG_COUNT
    -u TMUX
    -u TMUX_PANE
)
