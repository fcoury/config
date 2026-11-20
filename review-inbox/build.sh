#!/bin/sh
set -eu
cd "$(dirname "$0")"
out="${1:-$PWD/build}"
app="$out/Review Inbox.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
mkdir "$scratch/ReviewInbox.iconset"
cp Info.plist "$app/Contents/Info.plist"
xcrun swift icon.swift "$scratch/ReviewInbox.iconset"
iconutil -c icns "$scratch/ReviewInbox.iconset" -o "$app/Contents/Resources/ReviewInbox.icns"
xcrun swiftc -O -swift-version 5 -target "$(uname -m)-apple-macosx13.0" -parse-as-library \
    App.swift Model.swift InboxView.swift ReviewDetail.swift InboxStyle.swift DisplayPreferences.swift SettingsView.swift -o "$app/Contents/MacOS/ReviewInbox"
signing_identity="${REVIEW_INBOX_SIGNING_IDENTITY:--}"
codesign --force --sign "$signing_identity" --identifier dev.fcoury.ReviewInbox "$app"
codesign --verify --strict "$app"
printf '%s\n' "$app"
