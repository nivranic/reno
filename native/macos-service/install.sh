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

echo "Installed: $DEST"
echo "If this is the first run, initialise it once:"
echo "  $DEST/venv/bin/python $DEST/remote_mac_service.py init --upstream http://127.0.0.1:8765"
echo "Then open the pairing URL through an SSH tunnel."
