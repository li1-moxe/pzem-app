#!/usr/bin/env bash
set -euo pipefail

apk=${1:?Usage: verify-apk.sh path/to/file.apk}
tools="${ANDROIDSDK:-$HOME/.buildozer/android/platform/android-sdk}/build-tools/34.0.0"
"$tools/apksigner" verify --verbose "$apk"
"$tools/aapt" dump badging "$apk" | grep -E '^(package:|sdkVersion:|targetSdkVersion:|native-code:|uses-permission:)'

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
unzip -qo "$apk" 'classes*.dex' -d "$tmp"
for dex in "$tmp"/classes*.dex; do
    "$tools/dexdump" "$dex" | grep 'Class descriptor' >> "$tmp/classes"
done
for name in PythonScanCallback PythonBluetoothGattCallback; do
    for suffix in '' '$Interface'; do
        grep -F "Lcom/github/hbldh/bleak/${name}${suffix};" "$tmp/classes"
    done
done
unzip -p "$apk" assets/private.tar | tar -tzf - > "$tmp/files"
for module in main monitor android_scan; do
    grep -E "(^|/)$module\.pyc?$" "$tmp/files"
done
for abi in arm64-v8a armeabi-v7a; do
    unzip -p "$apk" "lib/$abi/libpybundle.so" | tar -tzf - > "$tmp/bundle"
    grep -E '/bleak/backends/p4android/client\.pyc?$' "$tmp/bundle"
    grep -E '/typing_extensions\.pyc?$' "$tmp/bundle"
    grep -E '/_sqlite3[^/]*\.so$' "$tmp/bundle"
done

# pip can silently install Linux x86 wheels for the build host. Check the ELF
# headers inside the Python bundles too, not only Android's top-level ABI list.
python3 - "$apk" <<'PY'
import sys
import tarfile
import zipfile


def check_elf(stream, expected, name):
    header = stream.read(20)
    if header[:4] != b"\x7fELF" or int.from_bytes(header[18:20], "little") != expected:
        raise SystemExit(f"Wrong native architecture or damaged library: {name}")


with zipfile.ZipFile(sys.argv[1]) as apk:
    for abi, machine in (("arm64-v8a", 183), ("armeabi-v7a", 40)):
        count = 0
        for path in apk.namelist():
            if not path.startswith(f"lib/{abi}/") or not path.endswith(".so"):
                continue
            with apk.open(path) as lib:
                if path.endswith("/libpybundle.so"):
                    with tarfile.open(fileobj=lib, mode="r|gz") as bundle:
                        for item in bundle:
                            if item.isfile() and item.name.endswith(".so"):
                                check_elf(bundle.extractfile(item), machine, item.name)
                                count += 1
                else:
                    check_elf(lib, machine, path)
                    count += 1
        print(f"{abi}: {count} native libraries verified")
PY
