#!/bin/zsh
set -eu
cd "${0:A:h}"
name="RUA Space Live"
dest="$name.app/Contents"
target="$(uname -m)-apple-macosx13.0"
tmp=$(/usr/bin/mktemp -d "${TMPDIR:-/tmp}/space-live.XXXXXXXX")
trap '/bin/rm -rf -- "$tmp"' EXIT

/usr/bin/plutil -lint macOS/Info.plist macOS/Capture.plist
/usr/bin/swiftc -O -parse-as-library -target "$target" macOS/SpaceLive.swift -o "$tmp/RUASpaceLive"
/usr/bin/swiftc -target "$target" macOS/SpaceIcon.swift -o "$tmp/SpaceIcon"
"$tmp/SpaceIcon" "$tmp/SpaceIcon.iconset"
/usr/bin/iconutil -c icns "$tmp/SpaceIcon.iconset" -o "$tmp/SpaceIcon.icns"

/bin/mkdir -p "$dest/MacOS" "$dest/Resources"
/bin/cp "$tmp/RUASpaceLive" "$dest/MacOS/RUASpaceLive"
/bin/cp "$tmp/SpaceIcon.icns" "$dest/Resources/SpaceIcon.icns"
/bin/cp macOS/Info.plist "$dest/Info.plist"
/usr/bin/codesign --force --sign - "$name.app"
/usr/bin/codesign --verify --strict "$name.app"
echo "Built $name.app. Keep the app next to run.command."
