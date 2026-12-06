# State paths and the tmux indicator of wlr-update
# (see docs/specs/2026-12-06-background-updates-design.md).
# Sourced by bin/meta/wlr-update and bin/tmux/wlr-tmux-on-start.

wlr_update_state_dir="${XDG_STATE_HOME:-$HOME/.local/state}/wlrenv/update"
wlr_update_pending_file="$wlr_update_state_dir/pending"

# Sets the tmux server option @wlr-update while steps wait, and unsets it otherwise. The status
# line shows it.
# Arguments: the tmux command and its socket options, for example: tmux -S SOCKET
wlr_update_publish_tmux() {
    if [ -s "$wlr_update_pending_file" ]; then
        "$@" set-option -g @wlr-update 1
    else
        "$@" set-option -gu @wlr-update
    fi
}
