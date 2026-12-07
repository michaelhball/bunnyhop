"""Drive the app on a disposable Android emulator: ADB, the screen's accessibility tree, and taps on labelled controls."""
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
APK = "android/app/build/outputs/apk/debug/app-debug.apk"
SCREEN = "/data/local/tmp/bunny-hop-ui.xml"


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


def read_screen():
    """Dump the screen's accessibility tree and return it. While the screen is still changing, uiautomator exits
    with an error or writes no file, and this raises CalledProcessError."""
    # A failed dump can leave the previous screen's file behind, so each read starts without one.
    adb("shell", "rm", "-f", SCREEN)
    adb("shell", "uiautomator", "dump", SCREEN)
    return current_tree()


def current_tree():
    """The accessibility tree from the last dump."""
    return ElementTree.fromstring(adb("shell", "cat", SCREEN))


def attempts(seconds):
    """Yield once, then again until the seconds have passed."""
    deadline = time.monotonic() + seconds
    yield
    while time.monotonic() < deadline:
        yield


def bounds(node):
    """A node's left, top, right, and bottom edges in pixels."""
    return tuple(map(int, re.findall(r"\d+", node.get("bounds"))))


def center(node):
    left, top, right, bottom = bounds(node)
    return (left + right) // 2, (top + bottom) // 2


def wait_for_text(label, scroll=False, editable=False):
    labels = []
    for _ in range(12):
        try:
            tree = read_screen()
        except subprocess.CalledProcessError:
            time.sleep(.5)
            continue
        labels = [node.get("text") for node in tree.iter("node") if node.get("text")]
        button = next((node for node in tree.iter("node") if node.get("text") == "Wait"), None)
        if button is not None and any(text.endswith("isn't responding") for text in labels):
            # A slow emulator can report its own System UI as unresponsive. Waiting lets the test continue.
            adb("shell", "input", "tap", *map(str, center(button)))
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
                left, top, right, bottom = bounds(listing)
                x = str((left + right) // 2)
                margin = (bottom - top) // 5
                adb("shell", "input", "swipe", x, str(bottom - margin), x, str(top + margin), "220")
        time.sleep(.2)
    raise AssertionError(f"Missing screen control {label!r}. Visible emulator labels: {labels!r}")


def stop_app():
    """Leave the app, wait until Android has stopped it, then kill it.

    The app saves its settings in the background, and Android finishes those writes when it stops the app. A kill
    while the app is in front can lose a setting the app saved a moment earlier.
    """
    adb("shell", "input", "keyevent", "KEYCODE_HOME")
    for _ in attempts(10):
        activities = adb("shell", "dumpsys", "activity", "-p", PACKAGE, "activities")
        if all(state in {"STOPPED", "DESTROYED"} for state in re.findall(r"^\s*state=(\w+)", activities, re.M)):
            break
        time.sleep(.1)
    else:
        raise AssertionError("Android did not stop the app after it left the screen")
    adb("shell", "am", "force-stop", PACKAGE)


def save_text(initial, replacement):
    # Input events issued while the previous menu is closing can go to its
    # window. Wait for the editable field to own focus before sending text.
    wait_for_text(initial, editable=True)
    adb("shell", "input", "text", replacement)
    wait_for_text(replacement, editable=True)
    tap("Save")


def tap(label, scroll=False, hold=False):
    x, y = map(str, center(wait_for_text(label, scroll)))
    if hold:
        adb("shell", "input", "swipe", x, y, x, y, "750")
    else:
        adb("shell", "input", "tap", x, y)


def expect_rotation(label, expected):
    for _ in range(4):
        wait_for_text(label)
        tree = current_tree()
        if tree.get("rotation") == expected:
            return
        time.sleep(.25)
    raise AssertionError(f"{label!r} rotated to {tree.get('rotation')}, expected {expected}")
