#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

p4a=.buildozer/p4a
if [[ ! -d "$p4a" ]]; then
    git clone --depth 1 --branch v2024.01.21 https://github.com/kivy/python-for-android.git "$p4a"
fi
test "$(git -C "$p4a" rev-parse HEAD)" = 957a3e5f8c270f7aa648ba185e5a68c1077a798d
sed -i 's/jcenter()/mavenCentral()/g' "$p4a/pythonforandroid/bootstraps/common/build/templates/build.tmpl.gradle"

# pip installs the Python side only. Gradle also needs the two JNI callbacks.
bleak=$(grep -oE 'bleak==[0-9.]+' buildozer.spec)
python -m pip download --only-binary=:all: --no-deps -d .buildozer "$bleak"
wheel=".buildozer/bleak-${bleak#*==}-py3-none-any.whl"
echo "3cb08e03039f6e477c276252540416b287d4e3de63a86732780ff93a2f6e73ef  $wheel" | sha256sum -c
unzip -qo "$wheel" 'bleak/backends/p4android/java/*' -d .buildozer/bleak-java
buildozer android debug
