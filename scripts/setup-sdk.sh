#!/usr/bin/env bash
set -euo pipefail
sdk=$HOME/.buildozer/android/platform/android-sdk
mkdir -p "$sdk"/{cmdline-tools,tools/bin}
manager="$sdk/cmdline-tools/latest/bin/sdkmanager"
if [[ ! -x "$manager" ]]; then
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    wget -q https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip -O "$tmp/tools.zip"
    echo "2d2d50857e4eb553af5a6dc3ad507a17adf43d115264b1afc116f95c92e5e258  $tmp/tools.zip" | sha256sum -c
    unzip -q "$tmp/tools.zip" -d "$tmp"
    mv "$tmp/cmdline-tools" "$sdk/cmdline-tools/latest"
fi
ln -sf "$manager" "$sdk/tools/bin/sdkmanager"
# 'yes' receives SIGPIPE after the last prompt. Check sdkmanager's own exit code.
yes | "$manager" --sdk_root="$sdk" --licenses > /dev/null || test "${PIPESTATUS[1]}" -eq 0
"$manager" --sdk_root="$sdk" "build-tools;34.0.0" "platforms;android-33" "platform-tools"
