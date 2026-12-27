#!/usr/bin/env bash
# API-mini customers-service cloudflared runner (same pattern as gateway tunnel).
# Token read from a 600-perm file, never printed.
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
set -euo pipefail
HOME="${HOME:-/home/hatch}"
TOKEN_FILE="$HOME/workspace/api-mini-platform/tunnel/token-customers.txt"
CF_BIN="$HOME/workspace/bin/cloudflared"
[ -s "$TOKEN_FILE" ] || { echo "tunnel token file missing: $TOKEN_FILE"; exit 1; }
[ -x "$CF_BIN" ] || { echo "cloudflared missing: $CF_BIN"; exit 1; }
printf 'nameserver 127.0.0.1\n' > /tmp/resolv-fwd.conf
exec unshare --mount bash -c \
  'mount --bind /tmp/resolv-fwd.conf /etc/resolv.conf && exec "$0" tunnel --no-autoupdate --protocol http2 run --token "$(cat "$1")"' \
  "$CF_BIN" "$TOKEN_FILE"
