#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
APP_SRC="$ROOT/RemoteMac.app"
DEST_DIR="$HOME/Applications"
DEST="$DEST_DIR/RemoteMac.app"
AGENT="$HOME/Library/LaunchAgents/com.remote-mac.menubar.plist"
UID_NUM=$(id -u)

if [ ! -x "$APP_SRC/Contents/MacOS/RemoteMacMenu" ]; then
  echo "RemoteMac.app 还没有构建；先运行 sh build.sh" >&2
  exit 1
fi

mkdir -p "$DEST_DIR" "$HOME/Library/LaunchAgents"

# Stop the old copy before replacing the bundle.
launchctl bootout "gui/$UID_NUM" "$AGENT" >/dev/null 2>&1 || true
pkill -x RemoteMacMenu >/dev/null 2>&1 || true
sleep 0.3

rm -rf "$DEST"
cp -R "$APP_SRC" "$DEST"

cat > "$AGENT" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.remote-mac.menubar</string>
  <key>ProgramArguments</key>
  <array>
    <string>$DEST/Contents/MacOS/RemoteMacMenu</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>ProcessType</key>
  <string>Interactive</string>
  <key>LimitLoadToSessionType</key>
  <string>Aqua</string>
</dict>
</plist>
PLIST

if ! launchctl bootstrap "gui/$UID_NUM" "$AGENT" >/dev/null 2>&1; then
  echo "LaunchAgent 启动失败，改用 open 启动菜单栏 app" >&2
  open "$DEST"
fi

sleep 1
if pgrep -x RemoteMacMenu >/dev/null 2>&1; then
  echo "installed: $DEST"
  echo "login agent: $AGENT"
else
  echo "app 已复制，但进程没有保持运行；查看 /tmp/RemoteMacMenu.log 或手动打开 $DEST" >&2
  exit 1
fi
