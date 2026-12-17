#!/bin/bash

# On good operating systems, .bash_profile is run on login shells only. It is best used to set
# environment variables (e.g. PATH modifications), since these are inherited by child processes.
# .bashrc is run on each new shell. It is best used to set aliases and define functions, since
# these are NOT inherited by child processes.

# On macOS, .bash_profile is run for each new GUI terminal (rather than on login), but child
# invocations of bash, such as by "exec bash", will still run .bashrc.

# It is common, but not universal, practice for one of .bash_profile and .bashrc to source the
# other one. It seems to me that the sensible approach is for .bash_profile to source .bashrc so
# that aliases and function definitions are available in login shells. Unfortunately, that's not
# necessarily the direction that all systems take.

# Because it's hard to predict when either of these will be run, this script is intended to be
# sourced by BOTH .bashrc and .bash_profile. It uses the WLR_ENV_BASH environment variable to avoid
# modifying the environment twice. In the not-altogether-unlikely event that it is sourced multiple
# times, it will redefine aliases and functions, but this is harmless.

# Because this script deliberately avoids making repeated alterations to the environment, it should
# be noted that if child commands (think tmux, venv, etc) also modify the PATH, these new
# modifications can take precedence even if those children hand off to another instance of bash.
# For example, if a Python script running in a venv calls a bash script, that bash script will see
# Python from the venv, not Python from pyenv or the system.


[ -n "$__ALIAS_STACK" ] && exit # xonsh source-bash or similar


if [ -d "$PWD" ] && ! [ -x "$PWD" ] && [ "$PWD" != "$HOME" ]; then
    echo "$PWD not navigable, changing to $HOME" >&2
    cd "$HOME"
fi


good_steps=()
warnings=()
err_steps=()

print_status() {
    if [ "${#good_steps[@]}" -gt 0 ]; then
        wlr-good "${good_steps[@]}"
    fi
    for warning in "${warnings[@]}"; do
        wlr-warn "$warning"
    done
    if [ "${#err_steps[@]}" -gt 0 ]; then
        wlr-err "${err_steps[@]}"
    fi
    good_steps=()
    warnings=()
    err_steps=()
}

wlr_interactive=
# Check both $TERM, $- interactive flag, AND that stdin is actually a terminal.
# The stdin check (-t 0) prevents tmux status bar scripts (e.g., tmux-continuum)
# from being detected as interactive - they inherit $TERM but have no TTY.
if [ -n "$TERM" ] && [ -t 0 ]; then
    case "$-" in
        *i*)
            wlr_interactive=y
            ;;
    esac
fi
[ -n "$INTELLIJ_ENVIRONMENT_READER" ] || [ -n "$VSCODE_RESOLVING_ENVIRONMENT" ] || [ -n "$CLAUDECODE" ] && wlr_interactive=

try_source() {
    if [ -r "$1" ]; then
        . "$1"
    else
        return 1
    fi
}


ensurepath() {
    head=
    if [ "$1" == "--head" ]; then
        head=y
        shift
    fi
    for t in "$@"; do
        if ! [ -d "$t" ]; then
            warnings+=("Warning: tried to add $t to PATH, but it is not a directory")
            continue
        fi
        if echo "$PATH" | grep -Eq "(^|:)$t($|:)"; then
            # Remove from PATH first if using --head (to move it to the front)
            if [ -n "$head" ]; then
                export PATH="$t:$(echo "$PATH" | sed -re "s#(^|:)$t(:|$)#\1#g;s/^://;s/:$//")"
            fi
        else
            if [ -n "$head" ]; then
                export PATH="$t:$PATH"
            else
                export PATH="$PATH:$t"
            fi
        fi
    done
}


# brew

if [ -x "/opt/homebrew/bin/brew" ]; then
    eval "$(/opt/homebrew/bin/brew shellenv)"
fi


# BSD coreutils suck, add gnubin to path
# https://apple.stackexchange.com/a/371984
# must be run early because new macOS doesn't even have realpath (!)

if command -v brew >/dev/null 2>&1; then
    HOMEBREW_PREFIX="$(brew --prefix)"
    for gnubin_dir in "$HOMEBREW_PREFIX"/opt/*/libexec/gnubin; do
        if [ "$gnubin_dir" == "$HOMEBREW_PREFIX"'/opt/*/libexec/gnubin' ]; then
            continue # glob failed to expand
        fi
        ensurepath --head "$gnubin_dir"
    done
fi


# Nix

if command -v nix >/dev/null 2>&1; then
    ensurepath --head "$HOME/.nix-profile/bin"

    # Nix-built curses programs (tmux among them) read only Nix's terminfo database, so they
    # reject terminal types that only the host OS defines, such as kmscon. Add the host's
    # directories. Directories in TERMINFO_DIRS come before the library's own database, but an
    # empty entry stands for that database, so the empty first entry keeps Nix's entries first.
    for t in /etc/terminfo /lib/terminfo /usr/share/terminfo; do
        if [ -d "$t" ] && [[ ":${TERMINFO_DIRS-}:" != *":$t:"* ]]; then
            export TERMINFO_DIRS="${TERMINFO_DIRS-}:$t"
        fi
    done
fi


# early environment setup

if [ -z "$WLR_UNALIASED_PATH" ]; then
    export WLR_UNALIASED_PATH="$PATH"
fi

# An inherited WLR_ENV_PATH can name a checkout that does not exist now (a removed worktree).
if [ -z "$WLR_ENV_PATH" ] || ! [ -r "$WLR_ENV_PATH/env.bash" ]; then
    export WLR_ENV_PATH="$HOME/.wlrenv"
    [ -n "$BASH_SOURCE" ] && export WLR_ENV_PATH="$(realpath "${BASH_SOURCE%/*}")"
fi

ensurepath "$WLR_ENV_PATH/bin/early"

# https://unix.stackexchange.com/a/9607
wlr_detect_ssh() {
    if [ -n "$SSH_CLIENT" ] || [ -n "$SSH_CONNECTION" ] || [ -n "$SSH_TTY" ]; then
        return 0
    else
        case $(ps -o comm= -p "$PPID") in
            sshd|*/sshd)
                return 0
                ;;
        esac
    fi
    return 1
}

wlr_detect_named_term() {
    # TODO: experiment with using git root instead of pwd for project-based sessions
    # git_root="$(git rev-parse --show-toplevel 2>/dev/null)" || git_root="$(pwd)"
    if [ -n "$__INTELLIJ_COMMAND_HISTFILE__" ]; then
        {
            pwd
            echo "$__INTELLIJ_COMMAND_HISTFILE__"
        } | sha256sum | cut -c1-7
        return 0
    elif [ -n "$VSCODE_SHELL_INTEGRATION" ] || [ -n "$ZED_TERM" ] || [ -n "$NVIM" ]; then
        pwd | sha256sum | cut -c1-7
        return 0
    fi
    return 1
}

wlr_suspect_tty() {
    if [ -n "$WLR_FIRST_SHELL" ]; then
        return 0
    fi
    # usually this is from IDEs' integrated terminals
    if [ "$(realpath "$(pwd)")" != "$(realpath "$HOME")" ]; then
        return 0
    fi
    if [ -n "$DISPLAY" ] || wlr_detect_ssh || [ "$(uname)" == 'Darwin' ]; then
        return 1
    fi
    case "$(tty)" in
        /dev/tty*)
            return 0
            ;;
    esac
    # kmscon replaces the kernel console on a VT, but gives the shell a pty
    if [ "$TERM" == 'kmscon' ]; then
        return 0
    fi
    return 1
}


# wrapper around exec for the shell/multiplexer handoffs below. On macOS, tmux
# (and friends) drop out of the per-user bootstrap namespace, which severs
# access to the pasteboard, TouchID-inside-tmux, and other per-user Mach
# services. reattach-to-user-namespace re-enters that namespace, so we route
# every handoff through it to keep the reattachment alive into the final
# interactive shell. The namespace is lost again when crossing into tmux, so we
# reattach once in the outer shell and once more inside tmux; WLR_REATTACHED
# records which context we've already handled so the re-exec doesn't loop. On
# systems without the shim (i.e. not macOS) this is a transparent exec.
wlr_exec() {
    if command -v reattach-to-user-namespace >/dev/null 2>&1; then
        local ctx=host
        [ -n "$TMUX" ] && ctx=tmux
        if [ "$WLR_REATTACHED" != "$ctx" ]; then
            export WLR_REATTACHED="$ctx"
            exec reattach-to-user-namespace "$@"
        fi
    fi
    exec "$@"
}

# Hand the terminal to a multiplexer. Unlike a plain wlr_exec, a multiplexer that fails (for
# example, tmux that rejects the terminal type) does not close the terminal: this shell stays,
# with a warning. When the multiplexer exits normally (detach, or the last pane closes), this
# shell exits too, as if exec had replaced it.
wlr_handoff() {
    local rc=0
    (wlr_exec "$@") || rc=$?
    if [ "$rc" -eq 0 ]; then
        exit 0
    fi
    warnings+=("${1##*/} exited with status $rc, continuing without it")
}


# invoke zellij/tmux, if applicable

if [ -n "$wlr_interactive" ]; then
    if [ -z "$WLR_NAMED_TERM" ] && term="$(wlr_detect_named_term)"; then
        print_status
        export WLR_NAMED_TERM="$term"
        wlr_handoff "$WLR_ENV_PATH/bin/tmux/wlr-tmux-attach" -A -s "$term" -c "$(pwd)"
    elif [ -n "$ZELLIJ" ] || [ -n "$TMUX" ]; then
        true
    elif [ "$WLR_TMUX" == 'n' ]; then
        warnings+=('tmux - skipping (disabled)')
    elif wlr_suspect_tty; then
        warnings+=('tmux - skipping (suspect tty)')
    elif command -v zellij >/dev/null 2>&1 && false; then # TODO re-enable
        print_status
        wlr_handoff zellij options --disable-mouse-mode
    elif command -v tmux >/dev/null 2>&1; then
        print_status
        wlr_handoff "$WLR_ENV_PATH/bin/tmux/wlr-tmux-attach"
    else
        err_steps+=('tmux/zellij')
    fi
fi


# enable checkwinsize (default on most systems, but not macOS)

shopt -s checkwinsize


# on macOS, prefer Secretive's agent socket if present, else fall back to SSH_AUTH_SOCK_LOCAL.
# In tmux and in ssh sessions, keep the agent that tmux or sshd gives
# (see docs/specs/2026-11-29-agent-selection-design.md).

if [ "$(uname)" == 'Darwin' ] && [ -z "$TMUX" ] && [ -z "$SSH_CONNECTION" ]; then
    if [ -S "$HOME/Library/Containers/com.maxgoedjen.Secretive.SecretAgent/Data/socket.ssh" ]; then
        export SSH_AUTH_SOCK="$HOME/Library/Containers/com.maxgoedjen.Secretive.SecretAgent/Data/socket.ssh"
    elif [ -n "$SSH_AUTH_SOCK_LOCAL" ]; then
        export SSH_AUTH_SOCK="$SSH_AUTH_SOCK_LOCAL"
    fi
fi


# load env vars from .wlrenv/env, .config/env, and .config/env_secret

try_source "$WLR_ENV_PATH/env"
try_source "${XDG_CONFIG_HOME:-$HOME/.config}/env"
try_source "${XDG_CONFIG_HOME:-$HOME/.config}/env_secret"


# show the update steps that wait for the user (a timer runs the update,
# see docs/specs/2026-12-06-background-updates-design.md)

wlr_update_pending="${XDG_STATE_HOME:-$HOME/.local/state}/wlrenv/update/pending"
if [ -n "$wlr_interactive" ] && [ -s "$wlr_update_pending" ]; then
    while IFS= read -r wlr_update_item; do
        warnings+=("wlr-update: $wlr_update_item")
    done <"$wlr_update_pending"
    unset wlr_update_item
fi
unset wlr_update_pending


# initialize PATH for custom aliases, wrappers, and scripts
ensurepath "$HOME/.local/bin" "$HOME/.cargo/bin" "$HOME/.ghcup/bin" 2>/dev/null # allow these to fail silently, they might not exist
while IFS=$'\n' read wlr_env_subdir; do
    ensurepath "$wlr_env_subdir"
done < <(find "$WLR_ENV_PATH/bin" -mindepth 1 -maxdepth 1 -type d -not -name .git)
unset wlr_env_subdir

# add private repo bin directories to PATH
if [ -d "$HOME/.wlrenv-private/bin" ]; then
    while IFS=$'\n' read wlr_env_private_subdir; do
        ensurepath "$wlr_env_private_subdir"
    done < <(find "$HOME/.wlrenv-private/bin" -mindepth 1 -maxdepth 1 -type d -not -name .git)
    unset wlr_env_private_subdir
fi


# Make FNM_MULTISHELL_PATH match the fnm multishell in PATH, or unset it and return 1 if PATH has
# none. In a Claude Code background session, PATH comes from the shell snapshot and
# FNM_MULTISHELL_PATH comes from the daemon. They can name different multishells. Then `fnm use`
# changes a multishell that is not in PATH and prints a warning.
__wlr_fnm_sync_multishell() {
    case ":$PATH:" in
        *":${FNM_MULTISHELL_PATH:-/nonexistent}/bin:"*) return 0 ;;
    esac
    local entry entries
    IFS=: read -ra entries <<< "$PATH"
    for entry in "${entries[@]}"; do
        case "$entry" in
            */fnm_multishells/*/bin)
                export FNM_MULTISHELL_PATH="${entry%/bin}"
                return 0
                ;;
        esac
    done
    unset FNM_MULTISHELL_PATH
    return 1
}

# set up fnm
if command -v fnm >/dev/null 2>&1; then
    if __wlr_fnm_sync_multishell; then
        # fnm already set up, we could replace it but Claude Code will clobber our path with the old one and break things
        # so just use the old multishell
        fnm use --silent-if-unchanged
    else
        export PATH="$(echo "$PATH" | tr ':' '\n' | grep -v 'fnm_multishells' | tr '\n' ':' | sed 's/:$//')"

        if eval "$(fnm env --version-file-strategy=recursive --resolve-engines=false --shell bash)"; then
            [ -n "$FNM_MULTISHELL_PATH" ] && fnm use --silent-if-unchanged
        else
            err_steps+=('fnm')
        fi
    fi
else
    err_steps+=('fnm')
fi

# disabled while I figure out the correct way to approach conda envs
# looks like some pyenv-related tools might be able to handle it?
wlr_setup_conda() {
    if ! command -v conda >/dev/null 2>&1; then
        err_steps+=('conda')
        return
    fi
    if ! [ -d "$HOME/.conda/envs/main" ]; then
        warnings+=('conda is installed, but main env is missing (conda create -n main to fix)')
        return
    fi
    if eval "$(conda shell.posix activate main)"; then
        good_steps+=('conda')
        return
    fi
    err_steps+=('conda')
}
# disabled by default while I figure out the correct way to approach conda envs
# maybe some pyenv-related tools can handle it?
# would like to have shims for conda env binaries (e.g. cadquery GUI)
# unsure how to handle python scripts that need a conda env (e.g. cadquery stl generator scripts)
[ -n "$WLR_CONDA" ] && wlr_setup_conda
unset wlr_setup_conda


# env-only mode (wlr-tmux-on-start): stop when the environment variables are set
if [ -n "$WLR_ENV_ONLY" ]; then
    return 0 2>/dev/null || exit 0
fi


# push the host-level variables into a running tmux server; see wlr_push_tmux_host_env
if [ -n "$wlr_interactive" ]; then
    . "$WLR_ENV_PATH/lib/wlr-tmux.bash"
    wlr_push_tmux_host_env
fi


# do host-specific autorun: WLR_FIRST_SHELL is set only in the autologin shell, which the display
# manager starts (~/.initial-session in the private overlay), not in the first terminal shell
if [ -n "$WLR_FIRST_SHELL" ]; then
    export WLR_FIRST_SHELL=
    if [ -x "$WLR_ENV_PATH/autorun/$HOSTNAME" ]; then
        exec "$WLR_ENV_PATH/autorun/$HOSTNAME"
    fi
fi


if [ -n "$wlr_interactive" ]; then
    # invoke xonsh, if applicable
    if [ "$WLR_XONSH" == 'n' ] || [ "$POETRY_ACTIVE" == '1' ]; then
        warnings+=('xonsh - skipping')
    elif command -v uv >/dev/null 2>&1; then
        print_status
        wlr-install-self
        export WLR_XONSH='n'  # avoid reentrancy on further executions of bash
        export XONSHRC="$WLR_ENV_PATH/xonshrc.py"
        wlr_exec xonsh
    elif command -v xonsh >/dev/null 2>&1; then
        print_status
        wlr-working 'xonsh'
        export WLR_XONSH='n'  # avoid reentrancy on further executions of bash
        export XONSHRC="$WLR_ENV_PATH/xonshrc.py"
        wlr_exec xonsh
    else
        err_steps+=('xonsh')
    fi
fi


# set up mise (after the xonsh handoff, since xonsh activates mise itself)
if command -v mise >/dev/null 2>&1; then
    # the activation hooks run from the prompt, so non-interactive shells use shims instead
    mise_activate_args=()
    [ -n "$wlr_interactive" ] || mise_activate_args+=(--shims)
    if mise_activate_script="$(mise activate bash "${mise_activate_args[@]}")"; then
        eval "$mise_activate_script"
        good_steps+=('mise')
    else
        err_steps+=('mise')
    fi
    unset mise_activate_args mise_activate_script
fi


# initialize completions and corrections

try_source /usr/share/git/completion/git-completion.bash || \
    try_source /usr/local/etc/profile.d/bash_completion.sh
try_source /usr/share/git/completion/git-prompt.sh
try_source /usr/share/doc/pkgfile/command-not-found.bash

if command -v thefuck >/dev/null 2>&1; then
    eval "$(thefuck --alias)"
    good_steps+=('thef***')
else
    err_steps+=('thef****')
fi


# set up prompt

# [wlr-update] while update steps wait for the user
wlr_update_ps1='\[\033[0;33m\]$([ -s "${XDG_STATE_HOME:-$HOME/.local/state}/wlrenv/update/pending" ] && printf "[wlr-update]")'
export PS1='\[\033[31m<\]\n\[\033[0G\033[m\]$(foo=$?; [ $foo -gt 0 ] && printf "[%s]" $foo; unset foo)'"$wlr_update_ps1"'\[\033[0;31m\]\t\[\033[0;32m\]\u@\h\[\033[0;34m\]\w\[\033[m\]\$ '
export PS4='$(foo=$?; [ $foo -gt 0 ] && printf "[%s]" $foo; unset foo)+ ${FUNCNAME[0]:+${FUNCNAME[0]}():}line ${LINENO}: '

if command -v __git_ps1 >/dev/null 2>&1; then
    export PS1='\[\033[31m<\]\n\[\033[0G\033[m\]$(foo=$?; [ $foo -gt 0 ] && printf "[%s]" $foo; unset foo)'"$wlr_update_ps1"'\[\033[0;31m\]\t\[\033[0;32m\]\u@\h\[\033[0;34m\]\w\[\033[0;33m\]$(__git_ps1 "(%s)")\[\033[m\]\$ '
fi
unset wlr_update_ps1


# use aliases to resolve naming conflicts and overwrite default behaviour

alias gap='git add -p' # some algebra package
alias gm='git merge' # graphicsmagick
alias gs='git status' # ghostscript

command -v grmx > /dev/null 2>&1 && alias grm='grmx' # macos, with brew: gnu rm

command -v bat >/dev/null 2>&1 && alias cat='bat'
if command -v lsx >/dev/null 2>&1 && command -v eza >/dev/null 2>&1; then
    alias ls='lsx'
elif command -v eza >/dev/null 2>&1; then
    alias ls='eza'
elif command -v exa >/dev/null 2>&1; then
    alias ls='exa'
fi
command -v nvim >/dev/null 2>&1 && alias vim='nvim'

command -v dd-shim >/dev/null 2>&1 && alias dd='dd-shim'
command -v gradle-shim >/dev/null 2>&1 && alias gradle='gradle-shim'
command -v rg-shim >/dev/null 2>&1 && alias rg='rg-shim'
command -v rsync-shim >/dev/null 2>&1 && alias rsync='rsync-shim'
command -v yay-shim >/dev/null 2>&1 && alias yay='yay-shim'

command -v k9sx > /dev/null 2>&1 && alias k9s='k9sx'

if [[ -x $(type -P wlr-codex-voice) && -x $(type -P codex) ]]; then
    alias codex='codex-voice-shim codex'
    type -P hyperspace >/dev/null && alias hyperspace='codex-voice-shim hyperspace'

    # Remote attach uses a noninteractive login shell and may call hyperspace
    # by absolute path. Neither case goes through the alias above.
    if [[ -n ${SSH_CONNECTION:-} && -z ${HYPERSPACE_CODEX_BIN:-} &&
          ${BASH_EXECUTION_STRING:-} =~ ^([^[:space:]]*/)?hyperspace' attach --no-remote ' &&
          -x $(type -P wlr-codex-input) ]]; then
        export HYPERSPACE_CODEX_BIN=wlr-codex-input
    fi
fi

# secwrap: wrap commands with secrets from pass/passage
# Wrap every config/env/* entry unconditionally so aliases work for binaries
# that appear after shell start (e.g. fnm-managed pnpm, npm i -g foo).
if command -v secwrap >/dev/null 2>&1; then
    while IFS= read -r cmd; do
        [ -n "$cmd" ] || continue
        alias "$cmd=secwrap -- $cmd"
    done < <(secwrap --list)
    unset cmd
fi

command -v sshx > /dev/null 2>&1 && alias ssh='sshx'
command -v sshfsx > /dev/null 2>&1 && alias sshfs='sshfsx'
command -v moshx > /dev/null 2>&1 && alias mosh='moshx'

# Only replace cd with pushd wrapper if not in IDE/tool environments
if [ -z "$INTELLIJ_ENVIRONMENT_READER" ] && [ -z "$VSCODE_RESOLVING_ENVIRONMENT" ] && [ -z "$CLAUDECODE" ]; then
    # The status is that of pushd or popd, not of the fnm check.
    __cd() {
        if [ $# -eq 0 ]; then
            popd >/dev/null 2>&1 || return
        else
            pushd -- "$1" >/dev/null || return
        fi
        if __wlr_fnm_sync_multishell; then fnm use --silent-if-unchanged; fi
    }
else
    # The status is that of cd, not of the fnm check.
    __cd() {
        if [ $# -gt 0 ]; then
            builtin cd "$@" || return
        fi
        if __wlr_fnm_sync_multishell; then fnm use --silent-if-unchanged; fi
    }
fi
alias cd='__cd'

mkcd() {
    local mkdir_opts=()
    if [ "$1" = "-p" ]; then
        mkdir_opts+=(-p)
        shift
    fi
    if [ $# -ne 1 ]; then
        printf 'Usage: mkcd [-p] DIRECTORY\n' >&2
        return 1
    fi
    mkdir "${mkdir_opts[@]}" "$1"
    pushd "$1" >/dev/null
}


# initialize try (experiment directory manager)
if [ -n "$wlr_interactive" ] && command -v try >/dev/null 2>&1; then
    eval "$(try init ~/src/tries)"
fi


[ -n "$wlr_interactive" ] && print_status


unset good_steps
unset warnings
unset err_steps
unset print_status
unset try_source
unset ensurepath
unset wlr_exec
unset wlr_handoff
unset wlr_detect_ssh
unset wlr_detect_named_term
unset wlr_suspect_tty
