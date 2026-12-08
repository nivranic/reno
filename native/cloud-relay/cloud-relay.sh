#!/bin/sh
# Keeps this Mac reachable from any network.
#
# One SSH connection to a public host publishes two loopback ports there:
#   8766  the Remote Mac service (what the DSH panel talks to)
#   22022 this Mac's own sshd, so administration works without the LAN
# The Windows bridge jumps through that host when the Mac's LAN address is not
# routable, and falls back to a direct connection when it is.
#
# Target comes from ~/Library/Application Support/RemoteMac/cloud-relay.conf:
#   CLOUD_HOST=<server>
#   CLOUD_PORT=<ssh port>
set -u

CONF="$HOME/Library/Application Support/RemoteMac/cloud-relay.conf"
KEY="$HOME/.ssh/reno_cloud_relay"
LOG="$HOME/Library/Logs/Reno/cloud-relay.log"
CLOUD_HOST=""
CLOUD_PORT=22
[ -f "$CONF" ] && . "$CONF"

mkdir -p "$(dirname "$LOG")"

if [ -z "$CLOUD_HOST" ]; then
  echo "$(/bin/date '+%F %T') no CLOUD_HOST in $CONF" >> "$LOG"
  exit 1
fi

# Only the recent tail is useful; keep the file from growing without bound.
if [ -f "$LOG" ] && [ "$(/usr/bin/stat -f%z "$LOG")" -gt 1048576 ]; then
  /usr/bin/tail -n 200 "$LOG" > "$LOG.tmp" && /bin/mv "$LOG.tmp" "$LOG"
fi

while true; do
  printf '%s connect\n' "$(/bin/date '+%F %T')" >> "$LOG"
  /usr/bin/ssh -N -i "$KEY" -p "$CLOUD_PORT" \
    -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes \
    -o UserKnownHostsFile="$HOME/.ssh/known_hosts" \
    -o ExitOnForwardFailure=yes -o ConnectTimeout=10 \
    -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -o TCPKeepAlive=yes \
    -R 127.0.0.1:8766:127.0.0.1:8766 \
    -R 127.0.0.1:22022:127.0.0.1:22 \
    "root@$CLOUD_HOST" >> "$LOG" 2>&1
  rc=$?
  printf '%s exit rc=%s; retry in 10s\n' "$(/bin/date '+%F %T')" "$rc" >> "$LOG"
  sleep 10
done
