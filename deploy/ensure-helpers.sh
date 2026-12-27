#!/usr/bin/env bash
# Ensure the shared Cloudflare edge helpers (DNS forwarder + TCP relay,
# owned by the Revenue Sentinel deploy) are running. Generic helpers used
# by every cloudflared on this VM. Started only if absent; never restarted
# or modified if already running. (Same pattern as FIND MY MONEY.)
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
set -u
HOME="${HOME:-/home/hatch}"
if [ -z "${HTTPS_PROXY:-}" ] && [ -f /etc/environment ]; then
  set -a; . /etc/environment; set +a
fi
SENTINEL_CF="$HOME/workspace/revenue-sentinel/deploy/cloudflared"
if ! pgrep -f "dns-forwarder.py" > /dev/null; then
  setsid nohup python3 "$SENTINEL_CF/dns-forwarder.py" \
    > "$HOME/workspace/api-mini-platform/deploy/dns-forwarder.log" 2>&1 < /dev/null &
  echo "dns-forwarder started"
fi
if ! pgrep -f "tcp-relay.py" > /dev/null; then
  setsid nohup python3 "$SENTINEL_CF/tcp-relay.py" \
    > "$HOME/workspace/api-mini-platform/deploy/tcp-relay.log" 2>&1 < /dev/null &
  echo "tcp-relay started"
fi
printf 'nameserver 127.0.0.1\n' > /tmp/resolv-fwd.conf
exit 0
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
