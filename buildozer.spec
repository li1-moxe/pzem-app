[app]
title = PZEM Monitor
package.name = pzem
package.domain = org.patric
version = 0.2

source.dir = .
source.include_exts = py,png,jpg,kv,atlas
source.exclude_dirs = tests,scripts,bin,kivy_env_312,venv
requirements = python3,kivy==2.3.0,pyjnius,android,sqlite3,bleak==3.1.0,typing_extensions==4.12.2,chardet==5.2.0
orientation = portrait
fullscreen = 0

# Prepared by scripts/build-apk.sh from the same wheel as the Python package.
android.add_src = .buildozer/bleak-java
p4a.source_dir = .buildozer/p4a
android.permissions = (name=android.permission.BLUETOOTH;maxSdkVersion=30),(name=android.permission.BLUETOOTH_ADMIN;maxSdkVersion=30),(name=android.permission.ACCESS_FINE_LOCATION;maxSdkVersion=30),(name=android.permission.BLUETOOTH_SCAN;usesPermissionFlags=neverForLocation),BLUETOOTH_CONNECT
android.api = 33
android.minapi = 24
android.ndk_api = 24
android.ndk = 25b
android.archs = arm64-v8a,armeabi-v7a
android.skip_update = True
android.ant_path = /usr/share/ant

[buildozer]
log_level = 2
warn_on_root = 0
