#!/bin/sh
set -eu
size=${1:?Pass the Rex font size in points}

# If Rex isn't running, set the starting size without launching it.
if ! /usr/bin/pgrep -x -u "$(id -u)" Rex >/dev/null; then
    exec /usr/bin/defaults write com.superlogical.rex Workspace.terminalFontPointSize -float "$size"
fi
client=$(/usr/sbin/scutil --get LocalHostName)
exec "$HOME/.local/bin/rex" --autostart=false --timeout 3s -C "$client" \
    do client.setting.terminal.typography.size value="$size"
