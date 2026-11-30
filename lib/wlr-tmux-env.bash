# Sourced before each Bash command of Claude Code (see bin/tmux/wlr-tmux-env and
# docs/specs/2026-11-29-tmux-first-use-design.md). Sets the host-level variables from the global
# environment of tmux. Each command is a new bash, so the debounce uses a cache file that
# wlr-tmux-env refreshes at most once each minute.

# The cache is sourced, so it must be in a directory of this user only: never in a shared /tmp.
__wlr_tmux_env_cache="${XDG_RUNTIME_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}}/wlr-tmux/host-env"
WLR_TMUX_ENV_STAMP=0
if [ -O "${__wlr_tmux_env_cache%/*}" ] && [ -O "$__wlr_tmux_env_cache" ]; then
    # shellcheck source=/dev/null
    . "$__wlr_tmux_env_cache"
fi
# EPOCHSECONDS needs bash 5. The date fallback is for bash 3.2 (the /bin/bash of macOS).
__wlr_tmux_env_now=${EPOCHSECONDS:-$(date +%s)}
if [ $((__wlr_tmux_env_now - ${WLR_TMUX_ENV_STAMP:-0})) -ge 60 ]; then
    "${WLR_ENV_PATH:-$HOME/.wlrenv}/bin/tmux/wlr-tmux-env" refresh-cache >/dev/null 2>&1 &&
        # shellcheck source=/dev/null
        [ -O "$__wlr_tmux_env_cache" ] && . "$__wlr_tmux_env_cache"
fi
unset __wlr_tmux_env_cache __wlr_tmux_env_now WLR_TMUX_ENV_STAMP
