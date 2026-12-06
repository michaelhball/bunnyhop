"""Exercise the actual QR scanner entry point on a disposable Android emulator."""
import atexit
import functools
import os
import re
import subprocess
import sys
import time
from xml.etree import ElementTree

PACKAGE = "com.agiantbunny.hop"
DECK = PACKAGE + "/dev.bunnyhop.DeckActivity"


def adb(*args):
    serial = os.environ.get("ANDROID_SERIAL", "")
    if sys.platform not in ("linux", "darwin") or not re.fullmatch(r"emulator-\d+", serial):
        raise SystemExit("Run Android UI tests with ANDROID_SERIAL set to a disposable emulator.")
    if sys.platform == "darwin":
        stop_server_at_exit()
    return subprocess.check_output(["adb", "-s", serial, *args], text=True, timeout=30).strip()


@functools.cache
def stop_server_at_exit():
    # A persistent ADB server on macOS took part in a kernel lock cycle with a VPN process,
    # so a macOS run stops the server when the script exits.
    atexit.register(subprocess.run, ["adb", "kill-server"], timeout=30)


def wait_for_text(label, scroll=False, editable=False):
    labels = []
    for _ in range(12):
        try:
            # A failed dump can leave the previous screen's file behind, so each read starts without one.
            adb("shell", "rm", "-f", "/data/local/tmp/bunny-hop-ui.xml")
            adb("shell", "uiautomator", "dump", "/data/local/tmp/bunny-hop-ui.xml")
            tree = ElementTree.fromstring(adb("shell", "cat", "/data/local/tmp/bunny-hop-ui.xml"))
        except subprocess.CalledProcessError:
            # While the screen is still changing, uiautomator exits with an error or writes no file.
            time.sleep(.5)
            continue
        labels = [node.get("text") for node in tree.iter("node") if node.get("text")]
        button = next((node for node in tree.iter("node") if node.get("text") == "Wait"), None)
        if button is not None and any(text.endswith("isn't responding") for text in labels):
            # A slow emulator can report its own System UI as unresponsive. Waiting lets the test continue.
            left, top, right, bottom = map(int, re.findall(r"\d+", button.get("bounds")))
            adb("shell", "input", "tap", str((left + right) // 2), str((top + bottom) // 2))
            time.sleep(1)
            continue
        for node in tree.iter("node"):
            if editable:
                if (node.get("class") == "android.widget.EditText" and node.get("focused") == "true"
                        and (not label or node.get("text", "") == label)):
                    return node
            elif label.casefold() in (node.get("text", "").casefold(), node.get("content-desc", "").casefold()):
                return node
        if scroll:
            listing = tree.find(".//node[@class='android.widget.ListView'][@scrollable='true']")
            if listing is None:
                listing = tree.find(".//node[@class='android.widget.ScrollView'][@scrollable='true']")
            if listing is not None:
                left, top, right, bottom = map(int, re.findall(r"\d+", listing.get("bounds")))
                x = str((left + right) // 2)
                margin = (bottom - top) // 5
                adb("shell", "input", "swipe", x, str(bottom - margin), x, str(top + margin), "220")
        time.sleep(.2)
    raise AssertionError(f"Missing screen control {label!r}. Visible emulator labels: {labels!r}")


def save_text(initial, replacement):
    # Input events issued while the previous menu is closing can go to its
    # window. Wait for the editable field to own focus before sending text.
    wait_for_text(initial, editable=True)
    adb("shell", "input", "text", replacement)
    wait_for_text(replacement, editable=True)
    tap("Save")


def tap(label, scroll=False, hold=False):
    left, top, right, bottom = map(int, re.findall(r"\d+", wait_for_text(label, scroll).get("bounds")))
    x, y = str((left + right) // 2), str((top + bottom) // 2)
    if hold:
        adb("shell", "input", "swipe", x, y, x, y, "750")
    else:
        adb("shell", "input", "tap", x, y)

def expect_rotation(label, expected):
    for _ in range(4):
        wait_for_text(label)
        tree = ElementTree.fromstring(adb("shell", "cat", "/data/local/tmp/bunny-hop-ui.xml"))
        if tree.get("rotation") == expected:
            return
        time.sleep(.25)
    raise AssertionError(f"{label!r} rotated to {tree.get('rotation')}, expected {expected}")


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
