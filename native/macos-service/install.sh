#!/bin/sh
set -eu

ROOT="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/Library/Application Support/RemoteMac/service"
LOG_DIR="$HOME/Library/Logs/RemoteMac"
PLIST="$HOME/Library/LaunchAgents/com.remote-mac.service.plist"
LABEL="com.remote-mac.service"
UID_NUM="$(id -u)"

mkdir -p "$DEST/static" "$LOG_DIR" "$HOME/Library/LaunchAgents"
cp "$ROOT/remote_mac_service.py" "$DEST/remote_mac_service.py"
cp "$ROOT"/static/* "$DEST/static/"
cp "$ROOT/requirements.txt" "$DEST/requirements.txt"
chmod 700 "$DEST" "$DEST/static"
chmod 600 "$DEST/remote_mac_service.py" "$DEST"/static/* "$DEST/requirements.txt"

if [ ! -x "$DEST/venv/bin/python" ]; then
  python3 -m venv "$DEST/venv"
fi
"$DEST/venv/bin/python" -m pip install --disable-pip-version-check --upgrade pip >/dev/null
"$DEST/venv/bin/python" -m pip install --disable-pip-version-check -r "$DEST/requirements.txt"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$DEST/venv/bin/python</string>
    <string>$DEST/remote_mac_service.py</string>
    <string>serve</string>
  </array>
  <key>WorkingDirectory</key><string>$DEST</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>$LOG_DIR/service.log</string>
  <key>StandardErrorPath</key><string>$LOG_DIR/service.error.log</string>
  <key>ProcessType</key><string>Background</string>
</dict>
</plist>
EOF
chmod 600 "$PLIST"

launchctl bootout "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 || true
sleep 1
launchctl bootstrap "gui/$UID_NUM" "$PLIST" >/dev/null 2>&1 || true
launchctl kickstart -k "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 || true

# -- memory watchdog ---------------------------------------------------------
# Alerts through the cloud server because the Feishu bot only accepts that IP.
cp "$ROOT/memwatch.sh" "$DEST/memwatch.sh"
chmod 700 "$DEST/memwatch.sh"

WATCH_CONF="$HOME/Library/Application Support/RemoteMac/cloud-relay.conf"
if [ ! -f "$WATCH_CONF" ]; then
  cat > "$WATCH_CONF" <<'EOF'
# Relay used by memwatch.sh: the server that is allowed to reach the Feishu bot.
# Uncomment and fill both lines, otherwise the watchdog logs "skip" and exits.
# CLOUD_HOST=
# CLOUD_PORT=22
EOF
  chmod 600 "$WATCH_CONF"
  echo "Memory alerts need $WATCH_CONF (CLOUD_HOST/CLOUD_PORT); left unfilled."
fi

WATCH_PLIST="$HOME/Library/LaunchAgents/com.remote-mac.memwatch.plist"
WATCH_LABEL="com.remote-mac.memwatch"

cat > "$WATCH_PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$WATCH_LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/sh</string>
    <string>$DEST/memwatch.sh</string>
  </array>
  <key>StartInterval</key><integer>300</integer>
  <key>RunAtLoad</key><false/>
  <key>ProcessType</key><string>Background</string>
  <key>StandardOutPath</key><string>$LOG_DIR/memwatch.out.log</string>
  <key>StandardErrorPath</key><string>$LOG_DIR/memwatch.err.log</string>
</dict>
</plist>
EOF
chmod 600 "$WATCH_PLIST"

launchctl bootout "gui/$UID_NUM/$WATCH_LABEL" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$UID_NUM" "$WATCH_PLIST" >/dev/null 2>&1 || true

echo "Installed: $DEST"
echo "If this is the first run, initialise it once:"
echo "  $DEST/venv/bin/python $DEST/remote_mac_service.py init --upstream http://127.0.0.1:8765"
echo "Then open the pairing URL through an SSH tunnel."
