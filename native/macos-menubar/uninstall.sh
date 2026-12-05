#!/bin/sh
set -eu

AGENT="$HOME/Library/LaunchAgents/com.remote-mac.menubar.plist"
DEST="$HOME/Applications/RemoteMac.app"
UID_NUM=$(id -u)

launchctl bootout "gui/$UID_NUM" "$AGENT" >/dev/null 2>&1 || true
pkill -x RemoteMacMenu >/dev/null 2>&1 || true
rm -f "$AGENT"
rm -rf "$DEST"

echo "removed RemoteMac menu bar app"
