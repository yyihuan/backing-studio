#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
export MACOSX_DEPLOYMENT_TARGET=14.0
settings=$(.venv/bin/python -m scripts.install_macos --build-settings "$@")
IFS='|' read -r name id state version <<< "$settings"
mkdir -p build
work=$(mktemp -d build/launcher-XXXXXXXX)
trap 'rm -rf "$work"' EXIT
target="$work/$name/Contents"
mkdir -p "$target/MacOS" "$target/Resources" "$work/Logo.iconset"
xcrun swiftc -swift-version 5 -O platform/macos/Launcher.swift -o "$target/MacOS/BackingStudio"
xcrun swift platform/macos/Icon.swift studio/web/mark.svg "$work/Logo.iconset"
iconutil -c icns "$work/Logo.iconset" -o "$target/Resources/Logo.icns"
cat > "$target/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>$id</string>
<key>CFBundleName</key><string>${name%.app}</string>
<key>StudioDataFolder</key><string>$state</string>
<key>CFBundleExecutable</key><string>BackingStudio</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleIconFile</key><string>Logo</string>
<key>CFBundleShortVersionString</key><string>$version</string>
<key>CFBundleVersion</key><string>1</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>LSUIElement</key><true/>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
# 只把运行所需代码放进应用，用户数据和可写环境留在 Application Support。
program="$target/Resources/program"
mkdir -p "$program/studio"
cp pyproject.toml uv.lock .python-version 启动伴奏工坊.command "$program/"
/usr/bin/rsync -a --exclude='__pycache__' --exclude='*.pyc' --exclude='.DS_Store' studio/ "$program/studio/"
plutil -lint "$target/Info.plist"
codesign --force --sign - "$work/$name"
codesign --verify --strict "$work/$name"
cd_path="build/$name"
if [[ -e "$cd_path" ]]; then
    [[ ! -L "$cd_path" && "$(plutil -extract CFBundleIdentifier raw "$cd_path/Contents/Info.plist")" == "$id" ]] || exit 1
    mv "$cd_path" "$work/previous.app"
fi
if ! mv "$work/$name" "$cd_path"; then
    if [[ -e "$work/previous.app" ]]; then mv "$work/previous.app" "$cd_path"; fi
    exit 1
fi
echo "已构建 $PWD/$cd_path"
