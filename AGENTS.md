# Device testing

Run Android UI tests on a local emulator or on the Linux CI emulator. On macOS, use Gradle for builds, unit tests, and lint, and use the native companion for local-network pairing. Never leave an Android Debug Bridge (ADB) server running on the Mac: a macOS watchdog diagnostic linked a persistent one to a kernel lock cycle with a VPN process during physical-device testing. Address every ADB command to the emulator by its serial (`adb -s emulator-5554`). When the check ends, stop the emulator with `adb -s emulator-5554 emu kill` and the server with `adb kill-server`, then confirm with `pgrep -lf adb` that no ADB process remains.

Pair real phones with the Mac companion over the local network. For an explicitly requested in-place test install on an already authorized phone, use a short-lived direct USB package-installer client with macOS network access denied. Verify the installed version and APK checksum with Android's package manager. MTP file transfer alone only stages an APK in Downloads.

Run automated browser-window closure tests in a separate browser process with a disposable profile. Closing a scratch window in the user's running Brave process during device testing crashed that process and required tab restoration. The window-identity fixtures in `mac/tests/mac_apps.test.js` also cover stale pins and same-title replacements.

# Pre-release versions

Starting at 0.0.6, advance the last component independently on each platform being released (0.0.7, 0.0.8, 0.0.9 and so on) until the first release. Increase Android’s versionCode and the Mac’s CFBundleVersion for each respective build.

# Mac companion version for phone features

When a phone feature needs newer Mac companion behaviour, raise the Mac version the phones require to the companion version that ships it: `MacVersion.REQUIRED` in `android/app/src/main/java/dev/bunnyhop/MacConnection.kt` and `MacVersion.required` in `ios/Connection/MacConnection.swift`. While the paired Mac reports an older version, or none, the phone asks the user to update bunnyhop on the Mac. Mac CI fails when a phone requires a version newer than the one in `mac/app/Info.plist`.
