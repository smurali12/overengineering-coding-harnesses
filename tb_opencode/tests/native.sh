#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
checkout="$root/.local/opencode"
test "$(bun --version)" = 1.4.4
test "$(git -C "$checkout" rev-parse HEAD)" = d98c6c183c72d0f9aa66108721b2a27c04936df2
entry=$(mktemp -d "$checkout/packages/sdk/test/native-live-policy.XXXXXXXX")
profile=$(mktemp -d)
trap 'rm -rf "$entry" "$profile"' EXIT
for file in unattended.ts native-live-plugin.ts native-live-policy.mjs; do cp "$root/native/$file" "$entry/"; done
cp "$root/tests/native-live-integration.test.ts" "$entry/"
env -i PATH="$PATH" HOME="$profile" XDG_CONFIG_HOME="$profile/config" XDG_DATA_HOME="$profile/data" XDG_STATE_HOME="$profile/state" XDG_CACHE_HOME="$profile/cache" bun test "$entry/native-live-integration.test.ts" "$@"
