# Shared setup for scripts that start or attach to tmux
# (see docs/specs/2026-11-29-agent-selection-design.md and
# docs/specs/2026-11-29-tmux-first-use-design.md).
#
# Source this file, then:
#   wlr_find_tmux             print the path of tmux; fails if there is none
#   "${wlr_tmux_clean_env[@]}" COMMAND...
#                             run COMMAND without the per-connection variables, so that a
#                             tmux server that COMMAND starts gets a clean global environment
#   wlr_env_name_is_local NAME
#                             succeed if NAME must not go into a shared environment
#   wlr_tmux_name_is_local NAME
#                             succeed if NAME must not go into the global environment of tmux
#   wlr_push_tmux_host_env    in an interactive local shell: copy the host variables into a running
#                             tmux server
#   wlr_tmux_host_vars        the host-level variables, which tmux shares with all panes
#   wlr_canonical_env [--login]
#                             print the variables that env.bash exports, without the local ones
#   wlr_tmux_start TMUX PLACEHOLDER
#                             start a server with the detached session PLACEHOLDER
#   wlr_tmux_wait_ready TMUX [TIMEOUT]
#                             wait until the server has restored the saved sessions
#   wlr_tmux_global_path TMUX print the PATH of the global environment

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
    -u WLR_FWD_IDENTITIES
    -u WLR_FWD_ORIGIN
    -u GIT_CONFIG_COUNT
    -u TMUX
    -u TMUX_PANE
)

# These variables describe the machine, not the client, so all panes can share them.
wlr_tmux_host_vars=(
    WAYLAND_DISPLAY
    NIRI_SOCKET
    DISPLAY
    XAUTHORITY
    XDG_CURRENT_DESKTOP
    XDG_SESSION_DESKTOP
    XDG_SESSION_TYPE
)

# Per-connection variables, shell reentrancy guards, and shell-internal variables. Services and
# tmux servers that start later would get stale values of them.
wlr_env_name_is_local() {
    case "$1" in
        SSH_* | TMUX | TMUX_* | GIT_CONFIG_* | PASSWORD_STORE_GPG_OPTS | WLR_FWD_*) return 0 ;;
        WLR_TMUX | WLR_XONSH | WLR_NAMED_TERM | WLR_FIRST_SHELL | WLR_REATTACHED) return 0 ;;
        _ | PWD | OLDPWD | SHLVL) return 0 ;;
    esac
    return 1
}

# As wlr_env_name_is_local, and also variables of the terminal, of the process that started the
# server, and of fnm, which env.bash sets up again in each pane.
wlr_tmux_name_is_local() {
    wlr_env_name_is_local "$1" && return 0
    case "$1" in
        TERM | TERM_PROGRAM | TERM_PROGRAM_VERSION | COLORTERM | WINDOWID) return 0 ;;
        INVOCATION_ID | JOURNAL_STREAM | MANAGERPID | SYSTEMD_EXEC_PID | NOTIFY_SOCKET) return 0 ;;
        FNM_* | CLAUDECODE | CLAUDE_CODE_ENTRYPOINT | WLR_ENV_ONLY) return 0 ;;
    esac
    return 1
}

# Each local shell outside tmux copies the host variables into a running tmux server. Shells do not
# import into systemd or dbus: services get their environment from environment.d and their units,
# and niri.service gets the canonical environment from wlr-niri-exec
# (docs/specs/2026-12-06-service-environment-design.md).
wlr_push_tmux_host_env() {
    [ -z "${TMUX:-}" ] && [ -z "${SSH_CONNECTION:-}" ] || return 0
    "${BASH_SOURCE[0]%/*}/../bin/tmux/wlr-tmux-env" push >/dev/null 2>&1 || true
}

# Runs env.bash in env-only mode in a new bash, and prints each variable that it exports as
# NAME=VALUE followed by a NUL. Leaves out the local variables (wlr_tmux_name_is_local) and the
# PATH entry of fnm, because env.bash makes a new one for each shell. With --login, the new bash
# first reads /etc/profile, as a login shell does: a systemd service does not have its variables.
wlr_canonical_env() {
    local repo entry name value
    local script='. "$1/env.bash" </dev/null >/dev/null 2>&1; exec env -0'
    repo="$(cd "${BASH_SOURCE[0]%/*}/.." && pwd)"
    if [ "${1:-}" = --login ]; then
        script='[ -r /etc/profile ] && . /etc/profile </dev/null >/dev/null 2>&1; '"$script"
    fi
    while IFS= read -r -d '' entry; do
        name=${entry%%=*}
        value=${entry#*=}
        [[ $name =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
        wlr_tmux_name_is_local "$name" && continue
        if [ "$name" = PATH ]; then
            value=$(printf '%s' "$value" | tr ':' '\n' | { grep -v fnm_multishells || true; } | paste -sd: -)
        fi
        printf '%s=%s\0' "$name" "$value"
    done < <(WLR_ENV_ONLY=1 "${wlr_tmux_clean_env[@]}" bash --noprofile --norc -c "$script" _ "$repo")
}

# Starts a server with the detached session PLACEHOLDER, so that the server has a session while it
# restores. The caller removes PLACEHOLDER when it has its own session. A server that a systemd
# unit starts goes into its own scope, so that it does not stop with the unit.
wlr_tmux_start() {
    local tmux_bin=$1 placeholder=$2
    local cmd=("${wlr_tmux_clean_env[@]}" "$tmux_bin" new-session -d -s "$placeholder")
    if [ -n "${INVOCATION_ID:-}" ] && command -v systemd-run >/dev/null 2>&1; then
        cmd=(systemd-run --user --scope --quiet --collect "${cmd[@]}")
    fi
    "${cmd[@]}"
}

# Waits until the server has restored the saved sessions (@wlr-ready), for at most TIMEOUT
# seconds (default 120). A server without @wlr-started did not run wlr-tmux-on-start (it started
# before this change, or without ~/.tmux.conf), so it counts as ready. Fails if no server runs or
# the time runs out.
wlr_tmux_wait_ready() {
    local tmux_bin=$1 timeout=${2:-120} start=$SECONDS
    while :; do
        "$tmux_bin" list-sessions >/dev/null 2>&1 || return 1
        [ "$("$tmux_bin" show-options -gqv @wlr-ready)" = 1 ] && return 0
        [ -n "$("$tmux_bin" show-options -gqv @wlr-started)" ] || return 0
        [ $((SECONDS - start)) -lt "$timeout" ] || return 1
        sleep 0.2
    done
}

# tmux gives a new pane the PATH of the client that makes it, not the PATH of the global
# environment. Prints the global PATH, for a client that makes panes to pass on.
wlr_tmux_global_path() {
    local line
    line=$("$1" show-environment -g PATH 2>/dev/null) || return 1
    [[ $line == PATH=* ]] || return 1
    printf '%s\n' "${line#PATH=}"
}
