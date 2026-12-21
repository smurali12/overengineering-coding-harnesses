#!/bin/sh
set -eu
umask 077
case "${OPENCODE_LIVE_MODEL:-}" in gpt-6-sol|gpt-6.2-sol) ;; *) exit 64 ;; esac
if [ -n "${OPENCODE_DIAGNOSTIC:-}" ]; then
  [ "${OPENCODE_LIVE_APPROVED:-}" = no ] && [ ! -e /native-profile ] || exit 64
  mkdir -p /native-profile/data/opencode /native-profile/config/opencode
else
[ "${OPENCODE_LIVE_APPROVED:-}" = yes ] || [ "${OPENCODE_AUTH_ONLY:-}" = 1 ]
[ -f /native-profile/data/opencode/opencode.db ]
fi
[ -S /run/opencode-broker/control.sock ]
[ ! -e /run/parity-controller.sock ]
[ ! -e /var/run/docker.sock ]
mkdir -p /out /tmp/opencode
exec env -i OPENCODE_DIAGNOSTIC_TASK="${OPENCODE_DIAGNOSTIC_TASK:-}" OPENCODE_DIAGNOSTIC="${OPENCODE_DIAGNOSTIC:-}" PATH=/usr/local/bin:/usr/bin:/bin SHELL=/bin/sh HOME=/tmp/opencode \
 XDG_DATA_HOME=/native-profile/data XDG_CONFIG_HOME=/native-profile/config \
 XDG_STATE_HOME=/tmp/opencode/state XDG_CACHE_HOME=/tmp/opencode/cache \
 OPENCODE_ACTIVE_SECONDS="${OPENCODE_ACTIVE_SECONDS:-90}" OPENCODE_TASK_INSTRUCTION="${OPENCODE_TASK_INSTRUCTION:-}" \
 OPENCODE_BROKER_KEY="$OPENCODE_BROKER_KEY" OPENCODE_LIVE_APPROVED="${OPENCODE_LIVE_APPROVED:-no}" OPENCODE_AUTH_ONLY="${OPENCODE_AUTH_ONLY:-0}" \
 bun /opt/opencode/packages/sdk/test/native-live-session.ts "$1" "$OPENCODE_LIVE_MODEL"
