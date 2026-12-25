[app]

title = PZEM Monitor
package.name = pzem
package.domain = org.patric

source.dir = .
source.include_exts = py,png,jpg,kv,atlas

version = 0.1

requirements = python3,kivy,bleak,pyjnius,typing_extensions,async-timeout,android
android.add_jars = bleak_ble.jar
p4a.branch = v2024.01.21

orientation = portrait
osx.python_version = 3
osx.kivy_version = 2.3.0

fullscreen = 0

android.permissions = BLUETOOTH,BLUETOOTH_ADMIN,BLUETOOTH_SCAN,BLUETOOTH_CONNECT,ACCESS_FINE_LOCATION,WRITE_EXTERNAL_STORAGE,READ_EXTERNAL_STORAGE
android.api = 33
android.minapi = 24
android.ndk_api = 24
android.archs = arm64-v8a,armeabi-v7a
android.sdk_build_tools = 34.0.0

[buildozer]

log_level = 2
warn_on_root = 1
p4a.branch = release-2024.01.07
source.exclude_dirs = kivy_env_312, .buildozer, .git, .github
