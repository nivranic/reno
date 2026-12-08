#!/bin/sh
# Keeps this Mac reachable from any network.
#
# Publishes the Remote Mac service (127.0.0.1:8766) on a public host's loopback,
# which is where the Windows cloud-bridge forwards localhost:8766 from. That
# path does not care which network either machine is on.
#
# Each forward runs on its own ssh connection on purpose. The relay key on the
# server carries permitlisten="127.0.0.1:8766", so any other listen port is
# refused; sharing one connection with ExitOnForwardFailure would take the
# service tunnel down with it.
#
# Target comes from ~/Library/Application Support/RemoteMac/cloud-relay.conf:
#   CLOUD_HOST=<server>
#   CLOUD_PORT=<ssh port>
#   RELAY_ADMIN_PORT=22022    # optional, publishes this Mac's sshd; off by
#                             # default because the server has to allow it
set -u

CONF="$HOME/Library/Application Support/RemoteMac/cloud-relay.conf"
KEY="$HOME/.ssh/reno_cloud_relay"
LOG="$HOME/Library/Logs/Reno/cloud-relay.log"
CLOUD_HOST=""
CLOUD_PORT=22
RELAY_ADMIN_PORT=""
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

relay_ssh() {
  /usr/bin/ssh -N -i "$KEY" -p "$CLOUD_PORT" \
    -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes \
    -o UserKnownHostsFile="$HOME/.ssh/known_hosts" \
    -o ExitOnForwardFailure=yes -o ConnectTimeout=10 \
    -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -o TCPKeepAlive=yes \
    "$@" "root@$CLOUD_HOST"
}

service_tunnel() {
  while true; do
    printf '%s service connect\n' "$(/bin/date '+%F %T')" >> "$LOG"
    relay_ssh -R 127.0.0.1:8766:127.0.0.1:8766 >> "$LOG" 2>&1
    rc=$?
    printf '%s service exit rc=%s; retry in 10s\n' "$(/bin/date '+%F %T')" "$rc" >> "$LOG"
    sleep 10
  done
}

admin_tunnel() {
  while true; do
    printf '%s admin connect port %s\n' "$(/bin/date '+%F %T')" "$RELAY_ADMIN_PORT" >> "$LOG"
    relay_ssh -R "127.0.0.1:$RELAY_ADMIN_PORT:127.0.0.1:22" >> "$LOG" 2>&1
    rc=$?
    printf '%s admin exit rc=%s; retry in 60s\n' "$(/bin/date '+%F %T')" "$rc" >> "$LOG"
    sleep 60
  done
}

service_tunnel &
if [ -n "$RELAY_ADMIN_PORT" ]; then
  admin_tunnel &
fi
wait
