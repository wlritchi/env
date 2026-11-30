# Starts the Hyperspace server for the custom.hyperspace-server user service.
# machines/hyperspace-server.nix wraps this file with writeShellApplication,
# which adds the shebang, `set -euo pipefail`, and PATH.
#
# Environment:
#   HYPERSPACE_DATA_DIR, HYPERSPACE_LISTEN_HOST, HYPERSPACE_PORT
#       Passed on to the server.
#   WLR_HYPERSPACE_CLIENT_HOST, WLR_HYPERSPACE_TOKEN_FILE
#       Optional. If the token file does not exist, make a workstation
#       credential for the host and write its token to the file.
#   WLR_HYPERSPACE_WAKE_TOKEN_FILE
#       Optional. If the file does not exist, make a wake credential for
#       subspace and write its token to the file.

log() {
    printf 'hyperspace-server-start: %s\n' "$*" >&2
}

# An existing token file stays as it is, even if its credential was revoked.
# Delete the file to get a new credential.
ensure_token() {
    local file="$1" tmp
    shift
    if [[ -e "$file" ]]; then
        return
    fi
    mkdir -p "$(dirname "$file")"
    tmp=$(mktemp "$file.XXXXXX")
    if ! hyperspace-new-credential "$@" >"$tmp"; then
        rm -f "$tmp"
        log "cannot make a credential for $file"
        exit 1
    fi
    chmod 600 "$tmp"
    mv "$tmp" "$file"
    log "wrote a new token to $file"
}

umask 077
mkdir -p "$HYPERSPACE_DATA_DIR"

if [[ -n "${WLR_HYPERSPACE_TOKEN_FILE:-}" ]]; then
    ensure_token "$WLR_HYPERSPACE_TOKEN_FILE" \
        --host "$WLR_HYPERSPACE_CLIENT_HOST" \
        --scopes append,read,grant --read all \
        --label "local workstation (custom.hyperspace-server)"
fi

if [[ -n "${WLR_HYPERSPACE_WAKE_TOKEN_FILE:-}" ]]; then
    ensure_token "$WLR_HYPERSPACE_WAKE_TOKEN_FILE" \
        --host subspace --scopes wake,reopen \
        --label "local subspace wakes (custom.hyperspace-server)"
fi

exec hyperspace-server
