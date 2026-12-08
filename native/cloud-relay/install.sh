#!/bin/sh
# Installs the cloud relay as a login LaunchAgent.
#
# Run this on the Mac. It copies cloud-relay.sh, writes (or keeps) the relay
# config, and loads com.reno.cloud-relay. The agent runs under caffeinate -s so
# the Mac does not sleep its network away; remove that argument from the plist
# if you would rather let it sleep.
set -eu

ROOT="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/Library/Application Support/RemoteMac"
LOG_DIR="$HOME/Library/Logs/Reno"
PLIST="$HOME/Library/LaunchAgents/com.reno.cloud-relay.plist"
LABEL="com.reno.cloud-relay"
UID_NUM="$(id -u)"

mkdir -p "$DEST" "$LOG_DIR" "$HOME/Library/LaunchAgents"
cp "$ROOT/cloud-relay.sh" "$DEST/cloud-relay.sh"
chmod 700 "$DEST/cloud-relay.sh"

if [ ! -f "$DEST/cloud-relay.conf" ]; then
  cat > "$DEST/cloud-relay.conf" <<'EOF'
# Jump host that publishes this Mac's service and sshd on its loopback.
# Fill both lines, then reload the agent.
# CLOUD_HOST=
# CLOUD_PORT=22
EOF
  chmod 600 "$DEST/cloud-relay.conf"
  echo "Edit $DEST/cloud-relay.conf first; the relay exits until CLOUD_HOST is set."
fi

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/caffeinate</string>
    <string>-s</string>
    <string>/bin/sh</string>
    <string>$DEST/cloud-relay.sh</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>15</integer>
  <key>ProcessType</key><string>Background</string>
  <key>StandardOutPath</key><string>$LOG_DIR/cloud-relay.out.log</string>
  <key>StandardErrorPath</key><string>$LOG_DIR/cloud-relay.err.log</string>
</dict>
</plist>
EOF
chmod 600 "$PLIST"

launchctl bootout "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 || true
sleep 1
launchctl bootstrap "gui/$UID_NUM" "$PLIST" >/dev/null 2>&1 || true
launchctl kickstart -k "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 || true

echo "Installed: $DEST/cloud-relay.sh"
echo "Log: $LOG_DIR/cloud-relay.log"
echo "Check: launchctl print gui/$UID_NUM/$LABEL | head -20"
