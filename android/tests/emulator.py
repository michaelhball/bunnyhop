"""Drive the app on a disposable Android emulator: ADB, the screen's accessibility tree from android/screen, and taps on
labelled controls."""
import atexit
import functools
import os
import re
import socket
import subprocess
import sys
import time
from xml.etree import ElementTree

PACKAGE = "com.agiantbunny.hop"
DECK = PACKAGE + "/dev.bunnyhop.DeckActivity"
APK = "android/app/build/outputs/apk/debug/app-debug.apk"
# android/screen serves the screen's accessibility tree from a process that runs for the whole test.
SCREEN_APK = "android/screen/build/outputs/apk/debug/screen-debug.apk"
SCREEN_READER = "dev.bunnyhop.screen/.ScreenServer"
last_tree = None
# A menu or dialog that an input event opens can take a moment to appear, so the first read after anything that can
# change the screen waits longer for the screen to stop changing.
screen_may_change = True


class ScreenUnavailable(Exception):
    """No window is active, as while one screen replaces another."""


def emulator():
    """The disposable emulator's serial. Refuses any other device, and a host that is neither Linux nor macOS."""
    serial = os.environ.get("ANDROID_SERIAL", "")
    if sys.platform not in ("linux", "darwin") or not re.fullmatch(r"emulator-\d+", serial):
        raise SystemExit("Run Android UI tests with ANDROID_SERIAL set to a disposable emulator.")
    if sys.platform == "darwin":
        stop_server_at_exit()
    return serial


def adb(*args):
    global screen_may_change
    screen_may_change = screen_may_change or args[:2] != ("shell", "dumpsys")
    return subprocess.check_output(["adb", "-s", emulator(), *args], text=True, timeout=30).strip()


@functools.cache
def stop_server_at_exit():
    # A persistent ADB server on macOS took part in a kernel lock cycle with a VPN process,
    # so a macOS run stops the server when the script exits.
    atexit.register(subprocess.run, ["adb", "kill-server"], timeout=30)


@functools.cache
def screen_reader():
    """Install and start the screen reader on the emulator, and return the local port forwarded to it."""
    adb("install", "-r", SCREEN_APK)
    reader = subprocess.Popen(["adb", "-s", emulator(), "shell", "am", "instrument", "-w", SCREEN_READER],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    port = int(adb("forward", "tcp:0", "localabstract:bunnyhop-screen"))

    def stop():
        try:
            ask(port, "quit")
        except OSError:
            pass
        try:
            reader.wait(timeout=10)
        except subprocess.TimeoutExpired:
            reader.kill()
    atexit.register(stop)
    for _ in range(100):
        # ADB accepts the forwarded connection and closes it at once until the reader listens.
        if ask(port, "ping") == "pong":
            return port
        time.sleep(.1)
    raise AssertionError("The screen reader did not start on the emulator.")


def ask(port, command):
    with socket.create_connection(("127.0.0.1", port), timeout=30) as connection:
        connection.sendall(command.encode() + b"\n")
        reply = b"".join(iter(lambda: connection.recv(1 << 16), b""))
    return reply.decode()


def type_text(text):
    """Put the text in place of the focused field's selection, as typing does, with the cursor at the field's end."""
    global screen_may_change
    screen_may_change = True
    reply = ask(screen_reader(), "type " + text)
    if reply != "typed":
        raise AssertionError(f"The screen reader could not type {text!r}: {reply}")


def read_screen():
    """Read the screen's accessibility tree, once the screen has settled, and return it."""
    global last_tree, screen_may_change
    settled = 750 if screen_may_change else 250
    screen_may_change = False
    reply = ask(screen_reader(), f"dump {settled}")
    if not reply:
        raise ScreenUnavailable()
    last_tree = ElementTree.fromstring(reply)
    return last_tree


def current_tree():
    """The accessibility tree from the last read."""
    return last_tree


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
    for _ in attempts(25):
        try:
            tree = read_screen()
        except ScreenUnavailable:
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
    type_text(replacement)
    wait_for_text(replacement, editable=True)
    tap("Save")


def tap(label, scroll=False, hold=False):
    x, y = map(str, center(wait_for_text(label, scroll)))
    if hold:
        adb("shell", "input", "swipe", x, y, x, y, "750")
    else:
        adb("shell", "input", "tap", x, y)


def expect_rotation(label, expected):
    for _ in attempts(10):
        wait_for_text(label)
        tree = current_tree()
        if tree.get("rotation") == expected:
            return
        time.sleep(.25)
    raise AssertionError(f"{label!r} rotated to {tree.get('rotation')}, expected {expected}")
