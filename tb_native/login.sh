#!/usr/bin/env bash
# Save subscription credentials for run.py, outside the repository.
#   ./login.sh claude   runs `claude setup-token`, then asks you to paste the token it printed
#   ./login.sh codex    signs a dedicated Codex profile in with your ChatGPT account
# Both are interactive (a browser opens). Credentials go to $NATIVE_SECRETS
# (default ~/.config/researcheval-native), readable only by you.
set -euo pipefail
umask 077
here="$(cd "$(dirname "$0")" && pwd)"
secrets="${NATIVE_SECRETS:-$HOME/.config/researcheval-native}"
mkdir -p "$secrets"
chmod 700 "$secrets"

case "${1:-}" in
  claude)
    claude setup-token
    printf 'Paste the token printed above (input hidden), then press Enter: '
    IFS= read -rs token
    echo
    case "$token" in
      sk-ant-*) ;;
      *) echo "That does not look like a Claude token (expected sk-ant-...)." >&2; exit 1 ;;
    esac
    printf '%s\n' "$token" > "$secrets/claude-oauth-token"
    chmod 600 "$secrets/claude-oauth-token"
    echo "saved $secrets/claude-oauth-token"
    ;;
  codex)
    codex="$here/.local/codex/node_modules/.bin/codex"
    [ -x "$codex" ] || { echo "install the pinned CLI first (see README)" >&2; exit 1; }
    home="$secrets/codex-home"
    mkdir -p "$home"
    # A file, not the macOS keychain, so Harbor can hand it to the container.
    printf 'cli_auth_credentials_store = "file"\n' > "$home/config.toml"
    CODEX_HOME="$home" "$codex" login
    chmod 600 "$home/auth.json"
    CODEX_HOME="$home" "$codex" login status
    echo "saved $home/auth.json"
    ;;
  *)
    echo "usage: $0 claude|codex" >&2
    exit 2
    ;;
esac
