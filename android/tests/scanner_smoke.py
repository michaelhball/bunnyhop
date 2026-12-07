"""Exercise the actual QR scanner entry point on a disposable Android emulator.

Run from the repository root: ANDROID_SERIAL=emulator-5554 python3 -m android.tests.scanner_smoke <path to the APK>
"""
import sys

from android.tests.emulator import DECK, PACKAGE, adb, expect_rotation, tap, wait_for_text


if __name__ == "__main__":
    assert adb("shell", "getprop", "ro.kernel.qemu") == "1", "Use a disposable emulator."
    adb("install", "-r", sys.argv[1])
    adb("shell", "pm", "clear", PACKAGE)
    adb("shell", "pm", "grant", PACKAGE, "android.permission.CAMERA")
    rotation = adb("shell", "wm", "user-rotation").split()
    prompt = "Scan the QR code in the bunnyhop Mac menu"
    try:
        adb("shell", "am", "start", "-n", DECK)
        for orientation in ("0", "1"):
            adb("shell", "wm", "user-rotation", "lock", orientation)
            expect_rotation("Pair your Mac", orientation)
            tap("Scan Mac QR code", scroll=True)
            expect_rotation(prompt, orientation)
            if orientation == "1":
                adb("shell", "wm", "user-rotation", "lock", "0")
                expect_rotation(prompt, "0")
            adb("shell", "input", "keyevent", "KEYCODE_BACK")
            wait_for_text("Scan Mac QR code", scroll=True)
        print("Scanner matched the deck in portrait and landscape, rotated live, and returned to the deck.")
    finally:
        adb("shell", "wm", "user-rotation", *rotation)
