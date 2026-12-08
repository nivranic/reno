#!/bin/sh
# Memory watchdog for the Mac that hosts this service.
#
# Why the cloud relay: the Feishu bot only accepts requests from one server's
# egress IP, so this Mac cannot post to the webhook directly. Instead it opens a
# short SSH connection with the same key the tunnel uses and lets that server
# send the message.
#
# Installed as com.remote-mac.memwatch (StartInterval 300). Silent unless a
# threshold is crossed; at most one alert per MEMWATCH_COOLDOWN seconds.
#
# The relay target is local configuration, not part of this repo. Create
# ~/Library/Application Support/RemoteMac/cloud-relay.conf with:
#   CLOUD_HOST=<server address>
#   CLOUD_PORT=<ssh port>
set -u

STATE="$HOME/Library/Application Support/RemoteMac/memwatch.state"
LOG="$HOME/Library/Logs/RemoteMac/memwatch.log"
COOLDOWN=${MEMWATCH_COOLDOWN:-3600}
KEY="$HOME/.ssh/reno_cloud_relay"
FREE_MIN=${MEMWATCH_FREE_MIN:-12}
ZC_MAX=${MEMWATCH_ZC_MAX:-120}
NODE_MAX=${MEMWATCH_NODE_MAX:-150}

CONF="$HOME/Library/Application Support/RemoteMac/cloud-relay.conf"
CLOUD_HOST=""
CLOUD_PORT=22
[ -f "$CONF" ] && . "$CONF"

mkdir -p "$(dirname "$LOG")"

if [ -z "$CLOUD_HOST" ]; then
  echo "$(/bin/date '+%F %T') skip: $CONF 里没有 CLOUD_HOST" >> "$LOG"
  exit 0
fi

free=$(/usr/bin/memory_pressure 2>/dev/null | /usr/bin/awk -F': *' '/free percentage/ {gsub("%","",$2); print $2; exit}')
[ -n "${free:-}" ] || free=100
zc=$(/usr/bin/pgrep -x ZCode 2>/dev/null | /usr/bin/wc -l | /usr/bin/tr -d ' ')
nd=$(/usr/bin/pgrep -x node 2>/dev/null | /usr/bin/wc -l | /usr/bin/tr -d ' ')

# Top five processes by resident memory, so the alert says what to look at
# instead of only that memory is low. rss comes in kilobytes.
MEM_TOTAL=$(/usr/bin/sysctl -n hw.memsize 2>/dev/null || echo 0)
top_mem() {
  /bin/ps -Ao rss=,comm= 2>/dev/null | /usr/bin/sort -rn -k1 | /usr/bin/head -5 | \
  /usr/bin/awk -v total="$MEM_TOTAL" '
    { mb = $1 / 1024; pct = (total > 0 ? ($1 * 1024 / total) * 100 : 0);
      name = $0; sub(/^[ \t]*[0-9]+[ \t]+/, "", name);
      n = split(name, parts, "/");
      printf "  %5.0f MB %4.1f%%  %s\n", mb, pct, parts[n] }'
}

reason=""
[ "$free" -lt "$FREE_MIN" ] 2>/dev/null && reason="可用内存 ${free}%"
[ "$zc" -ge "$ZC_MAX" ] 2>/dev/null && reason="${reason:+$reason · }ZCode 进程 ${zc} 个"
[ "$nd" -ge "$NODE_MAX" ] 2>/dev/null && reason="${reason:+$reason · }node 进程 ${nd} 个"

[ -n "$reason" ] || exit 0

now=$(/bin/date +%s)
last=0
[ -f "$STATE" ] && last=$(/bin/cat "$STATE" 2>/dev/null || echo 0)
[ $((now - last)) -lt "$COOLDOWN" ] && exit 0

ranks=$(top_mem)
[ -n "$ranks" ] || ranks="  (读不到进程列表)"

msg="⚠️ Mac 内存告警  $(/bin/date '+%F %H:%M')
${reason}

内存前五:
${ranks}

来源: $(/bin/hostname -s) · 阈值 可用<${FREE_MIN}% / ZCode>=${ZC_MAX} / node>=${NODE_MAX}"

printf '%s\n' "$msg" | /usr/bin/ssh -i "$KEY" -p "$CLOUD_PORT" \
  -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes \
  -o UserKnownHostsFile="$HOME/.ssh/known_hosts" -o ConnectTimeout=8 \
  "root@$CLOUD_HOST" "/usr/local/bin/feishu-notify.py --stdin" >> "$LOG" 2>&1
rc=$?
echo "$(/bin/date '+%F %T') rc=$rc $reason" >> "$LOG"
[ $rc -eq 0 ] && echo "$now" > "$STATE"
exit 0
