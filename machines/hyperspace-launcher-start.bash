# Starts `hyperspace launcher --stay` for the custom.hyperspace-launcher user
# service. machines/hyperspace-launcher.nix wraps this file with
# writeShellApplication, which adds the shebang and `set -euo pipefail`.
#
# The sessions that the launcher resumes get only some variables of this
# environment through `claude --bg` (see environmentFile in
# machines/hyperspace-launcher.nix).
#
# Environment:
#   WLR_HYPERSPACE
#       Path to the hyperspace client.
#   WLR_FWD
#       Optional. Path to bin/ssh/wlr-fwd. With it, the sessions use the
#       wlr-fwd agent links.
#   WLR_HYPERSPACE_ENV_FILE
#       Optional. Bash sources this file with `set -a` before the launcher
#       starts. If the file does not exist, the launcher starts without it.
#   WLR_HYPERSPACE_RESUME_HELD
#       Optional. 1 adds --resume-held: the launcher resumes the sessions that
#       a reboot or a crash interrupted.

log() {
    printf 'hyperspace-launcher-start: %s\n' "$*" >&2
}

# launchd gives a minimal PATH. The launcher finds `claude` on PATH, and the
# resumed sessions use the same PATH.
for dir in "$HOME/.local/bin" "$HOME/.nix-profile/bin"; do
    case ":$PATH:" in
        *":$dir:"*) ;;
        *) PATH="$dir:$PATH" ;;
    esac
done

# Some hosts install tools such as codex with `npm install -g` into the
# default Node.js version of fnm. A service does not run `fnm env`, so nothing
# puts that version on PATH. Add the directory of the default alias at the end
# of PATH, so that a package that npm installs (for example claude) cannot
# replace a program from Nix or the system. The alias is a symlink, so a later
# `fnm default` applies to the next program that the launcher starts. Search
# for the fnm directory in the same order as fnm.
fnm_dir=${FNM_DIR:-}
if [[ -z "$fnm_dir" ]]; then
    for dir in "${XDG_DATA_HOME:-$HOME/.local/share}/fnm" "$HOME/.fnm" \
        "$HOME/Library/Application Support/fnm"; do
        if [[ -d "$dir" ]]; then
            fnm_dir=$dir
            break
        fi
    done
fi
if [[ -n "$fnm_dir" && -d "$fnm_dir/aliases/default/bin" ]]; then
    case ":$PATH:" in
        *":$fnm_dir/aliases/default/bin:"*) ;;
        *) PATH="$PATH:$fnm_dir/aliases/default/bin" ;;
    esac
fi
export PATH

# A host can run the launcher before the file exists, so a missing file is
# not an error. An unreadable file is an error: sessions must not start with
# a partial environment.
if [[ -n "${WLR_HYPERSPACE_ENV_FILE:-}" ]]; then
    if [[ ! -e "$WLR_HYPERSPACE_ENV_FILE" && ! -L "$WLR_HYPERSPACE_ENV_FILE" ]]; then
        log "$WLR_HYPERSPACE_ENV_FILE does not exist; starting without it"
    elif [[ ! -r "$WLR_HYPERSPACE_ENV_FILE" ]]; then
        log "cannot read $WLR_HYPERSPACE_ENV_FILE"
        exit 1
    else
        set -a
        # shellcheck disable=SC1090
        source "$WLR_HYPERSPACE_ENV_FILE"
        set +a
    fi
fi

# Point the sessions at the wlr-fwd links, as tmux panes are (wlr-fwd
# tmux-setup), so that a key request goes to the machine that the user is at.
# Claude Code sessions also get the links from a SessionStart hook, but agy and
# Codex have no such hook. The service manager can hold an old SSH_AUTH_SOCK
# (systemctl --user set-environment overrides environment.d), so do not use
# the inherited value. This comes after the environment file, so the file
# cannot replace the links.
if [[ -n "${WLR_FWD:-}" && -x "$WLR_FWD" ]]; then
    # wlr-fwd finds its links in TMPDIR on macOS, and launchd does not always
    # set it. Without it, wlr-fwd would use another directory than the shells.
    if [[ "$(uname)" == Darwin && -z "${TMPDIR:-}" ]]; then
        TMPDIR="$(getconf DARWIN_USER_TEMP_DIR)" && export TMPDIR
    fi
    if fwd_dir="$("$WLR_FWD" dir)" && "$WLR_FWD" ensure >/dev/null; then
        export SSH_AUTH_SOCK="${fwd_dir%/}/ssh-agent.sock"
        export SSH_SK_HELPER="${WLR_FWD%/*}/wlr-sk-helper"
        unset SSH_AGENT_PID
    else
        log "wlr-fwd failed; sessions keep SSH_AUTH_SOCK=${SSH_AUTH_SOCK:-}"
    fi
fi

if [[ ! -x "$WLR_HYPERSPACE" ]]; then
    log "cannot run $WLR_HYPERSPACE: install the hyperspace client, or set custom.hyperspace-launcher.executable"
    exit 1
fi

args=(--stay)
if [[ "${WLR_HYPERSPACE_RESUME_HELD:-}" == 1 ]]; then
    args+=(--resume-held)
fi
exec "$WLR_HYPERSPACE" --quiet launcher "${args[@]}"
