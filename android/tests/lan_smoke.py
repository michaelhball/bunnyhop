"""Exercise certificate-pinned local-network pairing on the Linux CI emulator."""
import shlex
import re
import json
import ipaddress
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlencode
from xml.etree import ElementTree

from android.tests.scanner_smoke import DECK, PACKAGE, adb, expect_rotation, save_text, tap, wait_for_text
from mac import companion
from mac.iterm_focus import MissingTarget


class PairingHandler(companion.LANHandler):
    def reply(self, status, value):
        super().reply(status, value)
        if self.path == "/state" and status == 200:
            # The HTTP server creates one handler per accepted TLS socket.
            if getattr(self, "served_state", False):
                self.server.reused_state_socket.set()
            self.served_state = True

    def do_GET(self):
        if self.path == "/state" and getattr(self.server, "unavailable", False):
            return self.reply(503, {"error": "Test Mac unavailable"})
        return super().do_GET()

    def do_POST(self):
        if self.path == "/pair":
            self.server.negotiated = self.connection.version(), self.connection.cipher()[0]
        super().do_POST()

class EmulatorLANServer(companion.LANServer):
    def verify_request(self, request, address):
        # QEMU opens the connection on the runner itself. Accept only the local
        # source matching this listener, even when testing the second address.
        return address[0] == self.server_address[0]


def present_invite(port, fingerprint, invite):
    query = urlencode(dict(host="10.0.2.2", port=port, fp=fingerprint, invite=invite))
    link = shlex.quote("bunnyhop://pair?" + query)
    adb("shell", f"am start -a android.intent.action.VIEW -n {DECK} -d " + link)
    tap("Pair")

APK = "android/app/build/outputs/apk/debug/app-debug.apk"


def screenshot(name):
    dest = Path("android/app/build/smoke-screens")
    dest.mkdir(parents=True, exist_ok=True)
    remote = "/data/local/tmp/bunny-hop-preview.png"
    adb("shell", "screencap", "-p", remote)
    adb("pull", remote, str(dest / (name + ".png")))


def current_tree():
    return ElementTree.fromstring(adb("shell", "cat", "/data/local/tmp/bunny-hop-ui.xml"))


def assert_deck_holds_screen(expected):
    for _ in range(10):
        windows = adb("shell", "dumpsys", "window", "displays")
        if any("mHoldScreenWindow=" in line and PACKAGE in line for line in windows.splitlines()) == expected:
            return
        time.sleep(.2)
    raise AssertionError(f"Expected the deck to hold the screen on: {expected}")


def wait_for_action(action, *args):
    """Wait until the stand-in Mac's last action has these arguments. A tap reaches the Mac in the background."""
    for _ in range(50):
        if action.call_args == ((*args,), {}):
            return
        time.sleep(.1)
    raise AssertionError(f"Expected action{args!r}, last was {action.call_args!r}")


def wait_for_notice(*parts):
    labels = []
    for _ in range(12):
        try:
            adb("shell", "rm", "-f", "/data/local/tmp/bunny-hop-ui.xml")
            adb("shell", "uiautomator", "dump", "/data/local/tmp/bunny-hop-ui.xml")
            labels = [node.get("text", "") for node in current_tree().iter("node")]
        except subprocess.CalledProcessError:
            # While the screen is still changing, uiautomator exits with an error or writes no file.
            time.sleep(.2)
            continue
        if any(all(part in label for part in parts) for label in labels):
            return
        time.sleep(.2)
    raise AssertionError(f"Missing notice {parts!r}. Visible labels: {labels!r}")


def verify_grid_add(*tiles):
    assert wait_for_text("Add a button").get("enabled") == "true"
    for scroll in current_tree().iter("node"):
        if scroll.get("class") != "android.widget.ScrollView":
            continue
        labels = [node.get("content-desc") or node.get("text") for node in scroll.iter("node")]
        if "Add a button" in labels:
            assert all(tile in labels[:labels.index("Add a button")] for tile in tiles), labels
            return
    raise AssertionError("The add button is missing from the scrolling tile grid")


def centers(*labels):
    # Both ends of a drag must come from the same layout frame.
    wait_for_text(labels[0])
    nodes = list(current_tree().iter("node"))
    result = []
    for label in labels:
        node = next(n for n in nodes if label in (n.get("text"), n.get("content-desc")))
        left, top, right, bottom = map(int, re.findall(r"\d+", node.get("bounds")))
        result.append(((left + right) // 2, (top + bottom) // 2))
    return result


def drag(source, destination):
    start, end = centers(source, destination)
    adb("shell", "input", "draganddrop", *map(str, (*start, *end)), "1400")


def pin_tmux_window(window, session=None):
    tap("Add a button")
    tap("tmux window")
    if session:
        tap(session)
    tap(window)


def keyboard_frame():
    for _ in range(10):
        display = adb("shell", "dumpsys", "window", "displays")
        def frame(kind):
            for line in display.splitlines():
                if f"type={kind} " in line and "visible=true" in line:
                    match = re.search(r"frame=\[(\d+),(\d+)\]\[(\d+),(\d+)\]", line)
                    if match:
                        return list(map(int, match.groups()))
        ime, nav = frame("ime"), frame("navigationBars")
        if ime:
            left, top, right, bottom = ime
            if nav and top < nav[1] < bottom:
                bottom = nav[1]
            return left, top, right, bottom
        time.sleep(.2)
    raise AssertionError("The soft keyboard did not open")


def tap_keyboard_done():
    # Tap the lower right action key on the emulator's AOSP keyboard.
    left, top, right, bottom = keyboard_frame()
    x = left + (right - left) * 0.94
    y = bottom - (bottom - top) * 0.12
    adb("shell", "input", "tap", str(round(x)), str(round(y)))


def install_saved_layout(values):
    # Seed an older debug install's preferences, then use a normal in-place update.
    adb("shell", "am", "force-stop", PACKAGE)
    root = ElementTree.Element("map")
    for key, value in values.items():
        if isinstance(value, int):
            ElementTree.SubElement(root, "int", name=key, value=str(value))
        else:
            ElementTree.SubElement(root, "string", name=key).text = value if isinstance(value, str) else json.dumps(value)
    xml = shlex.quote(ElementTree.tostring(root, encoding="unicode"))
    write = "mkdir -p shared_prefs && printf %s " + xml + " > shared_prefs/DeckActivity.xml"
    adb("shell", f"run-as {PACKAGE} sh -c " + shlex.quote(write))
    adb("install", "-r", APK)
    adb("shell", "am", "start", "-n", DECK)


def verify_legacy_upgrade():
    pin = dict(label="Vara AI", kind="Brave Browser window", route="/apps/com.brave.Browser/window")
    install_saved_layout(dict(deckPages=[dict(title="Saved work", pins=[pin]), dict(title="Personal", pins=[])],
                              tmuxPins=[dict(label="Slack", kind="Mac app", route="/apps/com.tinyspeck.slackmacgap")],
                              currentPage=1))
    assert wait_for_text("Saved work").get("selected") == "true"
    wait_for_text("Vara AI, Brave Browser window")
    tap("tmux")
    wait_for_text("Slack, Mac app")
    drag("Saved work", "tmux")
    work_xy, tmux_xy = centers("Saved work", "tmux")
    assert work_xy[0] < tmux_xy[0], ("immediately after drop", work_xy, tmux_xy)

    old_tab = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    old_window = dict(label="Build", kind="tmux window", route="/tmux/42-100/$0:@2")
    other_window = dict(label="Notes", kind="tmux window", route="/tmux/42-100/$1:@3")
    pages = [dict(title="One", liveTmux=True, pins=[pin, old_window]),
             dict(title="Mixed", liveTmux=False, pins=[other_window, pin]),
             dict(title="Another live page", liveTmux=True, pins=[])]
    install_saved_layout(dict(deckPages=pages, currentPage=1, tmuxSource=old_tab, layoutVersion=2))
    assert wait_for_text("Mixed").get("selected") == "true"
    wait_for_text("Notes, tmux window")
    wait_for_text("Vara AI, Brave Browser window")
    preferences = ElementTree.fromstring(adb("shell", "run-as", PACKAGE, "cat", "shared_prefs/DeckActivity.xml"))
    assert preferences.find("int[@name='layoutVersion']").get("value") == "3"
    assert preferences.find("string[@name='tmuxSource']") is None
    upgraded = json.loads(preferences.find("string[@name='deckPages']").text)
    pages[0]["tmuxSource"] = pages[2]["tmuxSource"] = old_tab
    old_window["tmuxSource"] = other_window["tmuxSource"] = old_tab
    assert upgraded == pages, upgraded
    tap("Add a page")
    tap("Live tmux windows")
    save_text("tmux", "Offline")
    wait_for_text("Choose tmux session")
    verify_grid_add()
    adb("shell", "pm", "clear", PACKAGE)


def verify_changed_mac_address(original, context, devices, deck):
    # Use two real TLS endpoints on the disposable Linux runner. Keep local Mac
    # test servers loopback-only. A UDP route lookup here sends no packets.
    if sys.platform != "linux":
        return
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        route.connect(("10.0.2.2", 9))
        address = route.getsockname()[0]
    assert ipaddress.ip_address(address).is_private and not ipaddress.ip_address(address).is_loopback
    with EmulatorLANServer((address, original.server_port), context, devices, deck) as moved:
        moved.RequestHandlerClass = PairingHandler
        moved.reused_state_socket = threading.Event()
        thread = threading.Thread(target=moved.serve_forever, daemon=True)
        thread.start()
        try:
            original.unavailable = True
            wait_for_text("Retry")
            for old, new in (("10.0.2.2", address), (address, "10.0.2.2")):
                tap("Settings")
                tap("Connection details", scroll=True)
                tap("Change address…")
                save_text(old, new)
                wait_for_text("Connected to Mac")
                if new == address:
                    adb("shell", "am", "force-stop", PACKAGE)
                    adb("shell", "am", "start", "-n", DECK)
                    wait_for_text("Connected to Mac")
                    assert moved.reused_state_socket.wait(12), "The phone did not keep the new Mac address"
                    original.unavailable = False
        finally:
            original.unavailable = False
            moved.shutdown()
            thread.join()


def run():
    assert adb("shell", "getprop", "ro.kernel.qemu") == "1", "Use a disposable emulator."
    adb("shell", "svc", "wifi", "enable")
    # Pin logical width so the test exercises both sides of the responsive
    # layout independently of the runner's default virtual device profile.
    adb("shell", "wm", "density", "320")
    adb("shell", "wm", "size", "800x1600")
    adb("shell", "wm", "user-rotation", "lock", "0")
    adb("shell", "settings", "put", "secure", "show_ime_with_hard_keyboard", "1")
    verify_legacy_upgrade()
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        context, fingerprint = companion.identity(directory)
        devices = companion.Devices(directory / "phones")
        deck = Mock()
        # The fixture's buttons never date from before a restart.
        deck.follow_restart.side_effect = lambda path, source, session: (path, source, session)
        work_key, play_key = "42-100/$0", "42-100/$1"
        work_tab = dict(id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", tmux=True, name="tmux new -s old",
                        sessionName="QA work", sessionKey=work_key, location="Window 1 · Tab 1")
        play_tab = dict(id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", tmux=True, name="tmux attach",
                        sessionName="QA play", sessionKey=play_key, location="Window 2 · Tab 3")
        work_mirror = dict(work_tab, id="cccccccc-cccc-4ccc-8ccc-cccccccccccc", location="Window 3 · Tab 1")
        tabs = [work_tab]
        deck.discover_tabs.return_value = {"tabs": tabs}
        windows = [dict(target=f"$0:@{i}", pinRoute=f"/tmux/{work_key}:@{i}", name=name, detail=f"work · window {i}", active=i == 0)
                   for i, name in enumerate(["First", "Second"])]
        play = dict(target="$1:@2", pinRoute=f"/tmux/{play_key}:@2", name="Review", detail="play · window 0", active=True)
        foreground = []
        def state(source=None, session=None, focus=None):
            attached = {tab["id"]: tab for tab in tabs}
            keys = {tab.get("sessionKey") for tab in tabs}
            selected = session if session in (work_key, play_key) else None
            if not selected and source in attached:
                selected = attached[source].get("sessionKey")
            if not selected and len(tabs) == 1:
                selected = tabs[0].get("sessionKey")
            pins = [{k: row[k] for k in ("pinRoute", "name", "agentStatus", "agent") if k in row} for row in [*windows, play]]
            if selected not in keys or not selected:
                return {"focusRoutes": list(foreground) if focus else [], "windows": [], "pinWindows": pins, "needsTmuxClient": True, "notice": "Choose a tmux session."}
            return {"focusRoutes": list(foreground) if focus else [], "dictationControl": True, "windows": windows if selected == work_key else [play], "pinWindows": pins,
                    "sessionKey": selected, "notice": ""}
        deck.state.side_effect = state
        deck.action_lock = threading.Lock()
        def rename(target, name, source, expected_server=None, session=None):
            row, tab, key = (play, play_tab, play_key) if target == play["target"] else (windows[1], work_tab, work_key)
            assert (target, source, expected_server, session) == (row["target"], tab["id"], "42-100", key)
            if name == "Research" and windows[1]["name"] == "Second" and deck.rename_window.call_count == 1:
                raise ValueError("Window temporarily unavailable. Try again.")
            row["name"] = name
            return name
        deck.rename_window.side_effect = rename
        brave = {"id": "com.brave.Browser", "name": "Brave Browser", "running": True}
        apps = [dict(brave, running=False)]
        deck.mac_target.side_effect = lambda path, listing: {"items": list(apps)}
        deck.mac_apps.call.return_value = {"png": ""}
        chat = {"id": "cccccccc-1111-4111-8111-0123456789ab", "name": "Design review", "pinned": True}
        chat_states = {}
        deck.codex.snapshot.side_effect = lambda wanted: {k: v for k, v in chat_states.items() if k in wanted}
        session = {"id": "dddddddd-2222-4222-8222-0123456789ab", "name": "Release notes", "project": "atlas"}
        session_states = {}
        deck.claude_code_activity.side_effect = lambda wanted: {k: v for k, v in session_states.items() if k in wanted}
        tab_states = {}
        deck.tab_activity.side_effect = lambda wanted: {k: v for k, v in tab_states.items() if k in wanted}
        opencode_session = {"id": "ses_" + "Op3nC0de" * 3 + "Ab", "name": "Refactor parser", "project": "atlas"}
        opencode_states = {}
        deck.opencode.by_session.side_effect = lambda wanted: {k: v for k, v in opencode_states.items() if k in wanted}
        with patch("mac.conversations.recent_codex", return_value=[chat]), \
             patch("mac.conversations.recent_claude_code", return_value=[session]), \
             patch("mac.opencode.recent", return_value=[opencode_session]), \
             EmulatorLANServer(("127.0.0.1", 0), context, devices, deck) as server:
            server.RequestHandlerClass = PairingHandler
            server.reused_state_socket = threading.Event()
            port = server.server_port
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def relaunch():
                    adb("shell", "am", "force-stop", PACKAGE)
                    adb("shell", "am", "start", "-n", DECK)

                relaunch()
                wait_for_text("Pair your Mac")
                screenshot("first-hop-pair")
                tap("Set up later")
                wait_for_text("Continue setup")
                relaunch()
                tap("Continue setup")
                wait_for_text("Scan Mac QR code")
                invite = devices.issue()
                wrong_pin = ("1" if fingerprint[0] == "0" else "0") + fingerprint[1:]
                present_invite(port, wrong_pin, invite)
                wait_for_text("Pairing failed")
                tap("OK")
                assert not devices.hashes

                present_invite(port, fingerprint, invite)
                wait_for_text("Connected to Mac")
                assert len(devices.hashes) == 1
                wait_for_text("Open an app on your Mac, then refresh.")
                assert wait_for_text("Create page and button").get("enabled") == "false"
                apps[:] = [brave]
                tap("Refresh open apps")
                tap("Brave Browser")
                tap("My Mac")
                adb("shell", "input", "keycombination", "KEYCODE_CTRL_LEFT", "KEYCODE_A")
                adb("shell", "input", "text", "Launch")
                wait_for_text("Launch", editable=True)
                adb("shell", "input", "keyevent", "KEYCODE_BACK")
                tap("Set up later", scroll=True)
                wait_for_text("Continue setup")
                relaunch()
                tap("Continue setup")
                assert wait_for_text("Brave Browser").get("selected") == "true"
                wait_for_text("Launch")
                screenshot("first-hop-button")
                tap("Create page and button", scroll=True)
                wait_for_text("Try your first hop")
                relaunch()
                wait_for_text("Connected to Mac")
                wait_for_text("Try your first hop")
                assert wait_for_text("Launch").get("selected") == "true"
                screenshot("first-hop-try")
                deck.action.side_effect = ValueError("Open Brave Browser and try again.")
                tap("Brave Browser, Mac app")
                wait_for_text("Open Brave Browser and try again.")
                wait_for_text("Try your first hop")
                deck.action.side_effect = None
                tap("Brave Browser, Mac app")
                wait_for_text("First hop complete. Use + to add another button.")
                assert deck.action.call_count == 2
                deck.action.assert_called_with("/apps/com.brave.Browser", None, None)
                deck.action.reset_mock()
                relaunch()
                wait_for_text("Brave Browser, Mac app")
                assert all(n.get("text") != "Try your first hop" for n in current_tree().iter("node"))
                tap("Launch", hold=True)
                tap("Delete page")
                tap("Delete")
                assert server.reused_state_socket.wait(12), "Authenticated polls opened separate TLS connections"
                version, cipher = server.negotiated
                assert version == "TLSv1.3", version
                tap("Settings")
                display_pref = "Keep screen on while bunnyhop is open"
                assert wait_for_text(display_pref, scroll=True).get("checked") == "false"
                tap(display_pref)
                tap("Done")
                assert_deck_holds_screen(True)
                adb("shell", "dumpsys", "battery", "unplug")
                try:
                    assert_deck_holds_screen(True)
                    adb("shell", "input", "keyevent", "KEYCODE_HOME")
                    assert_deck_holds_screen(False)
                    relaunch()
                    wait_for_text("Connected to Mac")
                    assert_deck_holds_screen(True)
                finally:
                    adb("shell", "dumpsys", "battery", "reset")
                tap("Settings")
                assert wait_for_text(display_pref, scroll=True).get("checked") == "true"
                tap(display_pref)
                tap("Done")
                assert_deck_holds_screen(False)
                tap("Settings")
                tap("Hold to dictate")
                tap("Press Return after dictation")
                tap("Done")
                mic = "Hold to dictate · record on the Mac"
                tap(mic, hold=True)
                wait_for_text(mic)
                for _ in range(20):
                    commands = [c.args[0] for c in deck.action.call_args_list if c.args[0].startswith("/mic/")]
                    if len(commands) >= 2: break
                    time.sleep(.1)
                assert [s.rsplit("/", 1)[-1] for s in commands] == ["start-send", "finish"], commands
                assert commands[0].rsplit("/", 1)[0] == commands[1].rsplit("/", 1)[0]
                deck.action.reset_mock()
                tap("Settings")
                tap("Tap to start and finish")
                tap("Press Return after dictation")
                wait_for_text("Connection details", scroll=True)
                setup_labels = [node.get("text") for node in current_tree().iter("node")]
                assert "Choose tmux tab" not in setup_labels and "Choose tmux session" not in setup_labels
                tap("Connection details", scroll=True)
                wait_for_text("Mac address: 10.0.2.2\n" + cipher)
                tap("Change address…")
                wait_for_text("10.0.2.2", editable=True)
                tap("Save")
                wait_for_text("Connected to Mac")
                wait_for_text("+  Add your first page")
                verify_changed_mac_address(server, context, devices, deck)
                tap("Add a page")
                tap("Live tmux windows")
                wait_for_text("tmux", editable=True)
                tap("Save")

                def verify_columns(count):
                    for _ in range(4):
                        first, second = [list(map(int, re.findall(r"\d+", wait_for_text(label).get("bounds"))))[:2]
                                         for label in ("First, work · window 0", "Second, work · window 1")]
                        if count == 2 and first[1] == second[1] and first[0] < second[0]: return
                        if count == 1 and first[0] == second[0] and first[1] < second[1]: return
                    raise AssertionError(f"Expected {count} columns, got tile positions {first} and {second}")
                verify_columns(2)
                verify_grid_add("First, work · window 0", "Second, work · window 1")
                assert any(call.args == (work_tab["id"], work_key) and "com.googlecode.iterm2" in call.kwargs.get("focus", [])
                           for call in deck.state.call_args_list)
                adb("shell", "wm", "size", "640x1280")
                verify_columns(1)
                adb("shell", "wm", "size", "800x1600")
                verify_columns(2)
                adb("shell", "wm", "density", "480")
                verify_columns(1)
                adb("shell", "wm", "density", "320")
                verify_columns(2)
                windows[0].update(agentStatus="busy", agent="claude")
                windows[1].update(agentStatus="waiting", agent="claude")
                wait_for_text("First, work · window 0, Claude Working")
                wait_for_text("Second, work · window 1, Claude Needs input")
                screenshot("claude-window-status")
                for key in ("agentStatus", "agent"):
                    windows[0].pop(key)
                windows[1].update(agentStatus="idle", agent="claude")
                wait_for_text("Second, work · window 1, Claude Ready")
                windows[1].update(agentStatus="waiting", agent="codex")
                wait_for_text("Second, work · window 1, Codex Needs input")
                for key in ("agentStatus", "agent"):
                    windows[1].pop(key)
                tap("Second, work · window 1", hold=True)
                wait_for_text("Second", editable=True)
                screenshot("rename-tmux-window")
                save_text("Second", "Research")
                wait_for_text("Window temporarily unavailable. Try again.")
                wait_for_text("Research", editable=True)
                tap_keyboard_done()
                wait_for_text("Research, work · window 1")
                assert deck.rename_window.call_count == 2
                deck.rename_window.assert_called_with("$0:@1", "Research", work_tab["id"], "42-100", work_key)
                deck.action.assert_not_called()

                tap("Add a button")
                tap("Mac app or window")
                wait_for_text("Brave Browser")
                apps[:] = [{"id": "org.example.notes", "name": "Notes", "running": True}]
                tap("Refresh")
                tap("Notes")
                tap("Pin whole app")
                wait_for_text("Notes, Mac app")
                verify_grid_add("Notes, Mac app", "First, work · window 0", "Research, work · window 1")
                drag("Research, work · window 1", "Notes, Mac app")
                first, second = centers("Research, work · window 1", "Notes, Mac app")
                assert (first[1], first[0]) < (second[1], second[0]), (first, second)
                relaunch()
                wait_for_text("Connected to Mac")
                notes_xy, research_xy = centers("Notes, Mac app", "Research, work · window 1")
                assert (research_xy[1], research_xy[0]) < (notes_xy[1], notes_xy[0])
                closed = "This app is closed. Open it on your Mac to use this button."
                deck.action.side_effect = ValueError(closed)
                tap("Notes, Mac app")
                wait_for_text(closed)
                # The shortcut remains available and another action can follow.
                deck.action.side_effect = None
                tap("First, work · window 0")
                wait_for_text("Notes, Mac app")
                assert any(call.args[0] == "/apps/org.example.notes" for call in deck.action.call_args_list)

                tap("Add a page")
                tap("Blank page")
                save_text("", "Work")
                verify_grid_add()
                drag("Work", "tmux")
                relaunch()
                assert wait_for_text("Work").get("selected") == "true"
                work_xy, tmux_xy = centers("Work", "tmux")
                assert work_xy[0] < tmux_xy[0], ("after force-stop", work_xy, tmux_xy)
                pin_tmux_window("Research · work · window 1")
                tap("Research, tmux window")
                tap("Research, tmux window", hold=True)
                tap("Rename tmux window")
                save_text("Research", "Analysis")
                wait_for_text("Analysis, tmux window")
                deck.rename_window.assert_called_with("$0:@1", "Analysis", work_tab["id"], "42-100", work_key)
                windows[1].update(agentStatus="waiting", agent="claude")
                wait_for_text("Analysis, tmux window, Claude Needs input")
                for key in ("agentStatus", "agent"):
                    windows[1].pop(key)
                # A button whose window is gone offers to pick its window again from the same list.
                gone = "No tmux window called “Analysis” is open in the session “work”."
                deck.action.side_effect = MissingTarget(gone)
                place = centers("Analysis, tmux window")[0]
                tap("Analysis, tmux window")
                wait_for_text(gone)
                deck.action.side_effect = None
                tap("Pick again")
                tap("First · work · window 0")
                # A tmux button shows its window's name, so the button now reads First. It keeps its place.
                assert centers("First, tmux window")[0] == place, ("moved", place)
                tap("First, tmux window")
                wait_for_action(deck.action, f"/tmux/{work_key}:@0", work_tab["id"], work_key)
                # Pick again from the button's menu returns it to its window for the steps below.
                tap("First, tmux window", hold=True)
                tap("Pick again…")
                tap("Analysis · work · window 1")
                tap("Analysis, tmux window")
                wait_for_action(deck.action, f"/tmux/{work_key}:@1", work_tab["id"], work_key)
                tap("Work", hold=True)
                tap("Rename page")
                wait_for_text("Work", editable=True)
                adb("shell", "input", "keyevent", "KEYCODE_DEL")
                tap("Save")
                wait_for_text("Enter a value to save.")
                adb("shell", "input", "text", "Stu")
                def draft_width():
                    field = wait_for_text("Stu", editable=True)
                    left, _, right, _ = map(int, re.findall(r"\d+", field.get("bounds")))
                    return right - left
                portrait_width = draft_width()
                try:
                    adb("shell", "wm", "user-rotation", "lock", "1")
                    expect_rotation("Stu", "1")
                    assert draft_width() > portrait_width, "The editor did not adapt to the landscape window"
                    adb("shell", "input", "text", "dio")
                    wait_for_text("Studio", editable=True)
                    screenshot("rename-page-landscape")
                    keyboard_top = keyboard_frame()[1]
                    for action in ("Save", "Cancel"):
                        bounds = wait_for_text(action).get("bounds")
                        _, top, _, bottom = map(int, re.findall(r"\d+", bounds))
                        # The emulator runs at 320 dpi. All 48 dp of the touch target must be visible.
                        assert bottom - top >= 96 and bottom <= keyboard_top, (action, bounds, keyboard_top)
                    adb("shell", "input", "keyevent", "KEYCODE_ENTER")
                    assert wait_for_text("Studio").get("selected") == "true"
                finally:
                    adb("shell", "wm", "user-rotation", "lock", "0")
                expect_rotation("Studio", "0")

                tabs.extend([play_tab, work_mirror])
                tap("Add a page")
                tap("Live tmux windows")
                save_text("tmux", "Play")
                wait_for_text("QA work · Window 1 · Tab 1")
                wait_for_text("QA work · Window 3 · Tab 1")
                screenshot("tmux-client-picker")
                tap("QA play · Window 2 · Tab 3")
                wait_for_text("Review, play · window 0")
                assert any(call.args == (play_tab["id"], play_key) and "com.googlecode.iterm2" in call.kwargs.get("focus", [])
                           for call in deck.state.call_args_list)
                tap("tmux")
                wait_for_text("First, work · window 0")
                assert "Review, play · window 0" not in [node.get("content-desc") for node in current_tree().iter("node")]

                # Choose a window from Play for the Work live page and keep it bound to Play.
                pin_tmux_window("Review · play · window 0", "QA play · Window 2 · Tab 3")
                verify_grid_add("Notes, Mac app", "Review, tmux window", "First, work · window 0")
                tap("Review, tmux window")
                play.update(agentStatus="busy", agent="claude")
                wait_for_text("Review, tmux window, Claude Working")
                deck.action.assert_any_call(play["pinRoute"], play_tab["id"], play_key)
                for key in ("agentStatus", "agent"):
                    del play[key]
                tap("Review, tmux window", hold=True)
                tap("Rename tmux window")
                save_text("Review", "Shipped")
                wait_for_text("Shipped, tmux window")
                deck.rename_window.assert_called_with("$1:@2", "Shipped", play_tab["id"], "42-100", play_key)

                # The earlier drag put Studio before tmux. Swipe through the saved order.
                tap("Play")
                for current_tile, previous_tab in [("Shipped, play · window 0", "tmux"),
                                                   ("First, work · window 0", "Studio")]:
                    tile = wait_for_text(current_tile)
                    _, top, _, bottom = map(int, re.findall(r"\d+", tile.get("bounds")))
                    y = str((top + bottom) // 2)
                    adb("shell", "input", "swipe", "110", y, "670", y, "240")
                    assert wait_for_text(previous_tab).get("selected") == "true", previous_tab
                pin_tmux_window("Shipped · play · window 0", "QA play · Window 2 · Tab 3")
                verify_grid_add("Analysis, tmux window", "Shipped, tmux window")
                deck.action.reset_mock()
                tap("Analysis, tmux window")
                tap("Shipped, tmux window")
                tap("Add a button")
                deck.action.assert_any_call(windows[1]["pinRoute"], work_tab["id"], work_key)
                deck.action.assert_any_call(play["pinRoute"], play_tab["id"], play_key)
                tap("iTerm tab")
                tap("tmux attach · Window 2 · Tab 3")
                wait_for_text("tmux attach, iTerm tab")
                # A tab running a program other than its shell shows that the program is working.
                tab_states[play_tab["id"]] = {"status": "busy", "agent": "program", "program": "python3"}
                wait_for_text("tmux attach, iTerm tab, python3 Working")
                tab_states.clear()
                wait_for_text("tmux attach, iTerm tab")

                # Save a live page with no clients. Its inline chooser binds just that page
                # when the clients return.
                tabs.clear()
                tap("Studio", hold=True)
                tap("Show live tmux windows")
                wait_for_text("Choose tmux session")
                tabs.extend([play_tab, work_mirror, work_tab])
                tap("Choose tmux session")
                tap("QA work · Window 1 · Tab 1")
                wait_for_text("First, work · window 0")
                tap("Play")
                wait_for_text("Shipped, play · window 0")
                tap("Play", hold=True)
                tap("Choose tmux session")
                assert wait_for_text("QA play · Window 2 · Tab 3").get("checked") == "true"
                tap("Cancel")

                # The page still owns the same session if its original iTerm tab is replaced.
                new_tab = dict(play_tab, id="dddddddd-dddd-4ddd-8ddd-dddddddddddd", location="Window 4 · Tab 2")
                tabs[tabs.index(play_tab)] = new_tab
                tap("Play", hold=True)
                tap("Choose tmux session")
                assert wait_for_text("QA play · Window 4 · Tab 2").get("checked") == "true"
                tap("Cancel")
                tabs[tabs.index(new_tab)] = play_tab

                # Older companions provide only iTerm titles and locations. Use the tab ID
                # to preserve selection even if the order changes.
                deck.discover_tabs.return_value = {"tabs": [
                    {k: v for k, v in tab.items() if k not in {"sessionName", "sessionKey"}} for tab in reversed(tabs)]}
                tap("Play", hold=True)
                tap("Choose tmux session")
                assert wait_for_text("Window 2 · Tab 3").get("checked") == "true"
                wait_for_text("Window 1 · Tab 1")
                tap("Cancel")
                deck.discover_tabs.return_value = {"tabs": tabs}
                server.unavailable = True
                wait_for_text("Retry")
                tap("Retry")
                server.unavailable = False
                wait_for_text("Connected to Mac")
                assert any(call.args[0] == "/tmux/42-100/$0:@1" for call in deck.action.call_args_list)
                tap("Add a page")
                tap("Blank page")
                save_text("", "Tiny")
                tap("Tiny", hold=True)
                tap("Delete page")
                tap("Delete")
                tap("tmux")
                wait_for_text("Notes, Mac app")
                adb("install", "-r", APK)
                adb("shell", "am", "start", "-n", DECK)
                wait_for_text("Connected to Mac")
                wait_for_text("Notes, Mac app")
                tap("Studio")
                wait_for_text("Analysis, tmux window")
                wait_for_text("Shipped, tmux window")
                wait_for_text("First, work · window 0")
                tap("Play")
                wait_for_text("Shipped, play · window 0")

                slack = {"id": "com.tinyspeck.slackmacgap", "name": "Slack", "running": True}
                apps[:] = [slack]
                for title, route in [("Unread threads", "/slack/unread-threads"), ("Unread activity", "/slack/unread-activity")]:
                    tap("Add a button")
                    tap("Mac app or window")
                    tap("Slack")
                    if "slackActivity" not in slack:
                        wait_for_text("Pin To-dos")
                        assert not any(n.get("text") == "Pin unread threads" for n in current_tree().iter("node"))
                        tap("Cancel")
                        slack["slackActivity"] = True
                        tap("Add a button")
                        tap("Mac app or window")
                        tap("Slack")
                    tap("Pin " + title.lower())
                    tap(title + ", Slack")
                    wait_for_text("Connected to Mac")
                    assert any(call.args[0] == route for call in deck.action.call_args_list)
                apps[:] = [{"id": "com.openai.codex", "name": "Codex", "running": True}]
                tap("Add a button")
                tap("Mac app or window")
                tap("Codex")
                tap("Choose a Codex chat…")
                tap(chat["name"])
                label = chat["name"] + ", Codex chat"
                wait_for_text(label)
                chat_states[chat["id"]] = "busy"
                wait_for_text(label + ", Codex Working")
                chat_states[chat["id"]] = "idle"
                tap(label + ", Codex Ready")
                wait_for_text("Connected to Mac")
                deck.action.assert_any_call("/chat/codex/" + chat["id"], None, None)
                apps[:] = [{"id": "com.anthropic.claudefordesktop", "name": "Claude", "running": True}]
                tap("Add a button")
                tap("Mac app or window")
                tap("Claude")
                tap("Choose a Claude Code session…")
                tap(session["name"])
                session_label = session["name"] + ", Claude Code session"
                wait_for_text(session_label)
                session_states[session["id"]] = "waiting"
                tap(session_label + ", Claude Needs input")
                wait_for_text("Connected to Mac")
                deck.action.assert_any_call("/chat/claude-code/" + session["id"], None, None)
                apps[:] = [{"id": "ai.opencode.desktop", "name": "OpenCode", "running": True}]
                tap("Add a button")
                tap("Mac app or window")
                tap("OpenCode")
                tap("Choose an OpenCode session…")
                tap(opencode_session["name"])
                opencode_label = opencode_session["name"] + ", OpenCode session"
                wait_for_text(opencode_label)
                opencode_states[opencode_session["id"]] = "busy"
                tap(opencode_label + ", OpenCode Working")
                wait_for_text("Connected to Mac")
                deck.action.assert_any_call("/chat/opencode/" + opencode_session["id"], None, None)
                apps[:] = [{"id": "com.openai.codex", "name": "Codex", "running": True}]
                chat_states.clear()
                wait_for_text(label)
                chat_states[chat["id"]] = "busy"
                wait_for_text(label + ", Codex Working")
                actions_before = deck.action.call_count
                # Break both paths to the fixture even if the emulator falls back to cellular.
                # Changing the emulator's real Wi-Fi link must produce a notice of its own.
                server.unavailable = True
                try:
                    adb("shell", "svc", "wifi", "disable")
                    wait_for_notice("Network changed.")
                    wait_for_text("Retry")
                    tap(label)
                    wait_for_notice("Tap your button again once connected.")
                    assert deck.action.call_count == actions_before
                finally:
                    adb("shell", "svc", "wifi", "enable")
                    server.unavailable = False
                wait_for_text(label + ", Codex Working")
                wait_for_text("Reconnected. Tap your button again.")
                assert deck.action.call_count == actions_before, "A disconnected tap was replayed"
                tap(label + ", Codex Working")
                wait_for_text("Connected to Mac")
                assert deck.action.call_count == actions_before + 1
                devices.revoke()
                wait_for_text("Disconnected by Mac. Pair again to reconnect.")
                wait_for_text("Pair Mac")
                # Put a different Mac behind the exact same network address.
                other_root = directory / "second-mac"
                other_context, other_fp = companion.identity(other_root)
                other_devices = companion.Devices(other_root / "phones")
                server.context, server.devices = other_context, other_devices
                present_invite(port, other_fp, other_devices.issue())
                wait_for_text("Make your first button")
                tap("Codex")
                tap("Create page and button", scroll=True)
                wait_for_text("Codex, Mac app")
                assert wait_for_text("My Mac").get("selected") == "true"
                tap("Codex, Mac app")
                wait_for_text("First hop complete. Use + to add another button.")
                other_devices.revoke()
                wait_for_text("Pair Mac")
                relaunch()
                wait_for_text("Codex, Mac app")
                server.context, server.devices = context, devices
                present_invite(port, fingerprint, devices.issue())
                wait_for_text(label + ", Codex Working")
                relaunch()
                wait_for_text(label + ", Codex Working")
                devices.revoke()
                wait_for_text("Pair Mac")
                server.context, server.devices = other_context, other_devices
                present_invite(port, other_fp, other_devices.issue())
                wait_for_text("Codex, Mac app")
                assert wait_for_text("My Mac").get("selected") == "true"
                tab_id = "tab_42_123.000_77"
                route = "/apps/com.brave.Browser/" + tab_id
                tabs_path = "/apps/com.brave.Browser/tabs"
                apps[:] = [dict(brave, browserTabs=True)]
                deck.mac_target.side_effect = lambda path, listing: {"items": [
                    {"name": "Sprint board", "id": tab_id, "location": "Window 2 · Tab 3"}
                ] if path == tabs_path else list(apps)}
                tap("Add a button")
                tap("Mac app or window")
                tap("Brave Browser")
                tap("Choose a tab…")
                tap("Sprint board")
                tap("Save")
                button = "Sprint board, Brave Browser tab"
                tap(button)
                wait_for_text("Connected to Mac")
                deck.action.assert_any_call(route, None, None)
                # Change foreground independently of the most recently tapped tile.
                for focused in (route, "/apps/com.openai.codex", "/apps/org.example.Elsewhere"):
                    foreground[:] = [focused]
                    for _ in range(8):
                        wait_for_text(button)  # Refresh the emulator accessibility snapshot.
                        tree = current_tree()
                        selected_buttons = {n.get("content-desc") for n in tree.iter("node")
                                            if n.get("selected") == "true" and n.get("content-desc") in {button, "Codex, Mac app"}}
                        expected = {route: {button}, "/apps/com.openai.codex": {"Codex, Mac app"}}.get(focused, set())
                        if selected_buttons == expected: break
                        time.sleep(.25)
                    else: raise AssertionError("The Android focus ring did not follow the Mac")
                print(f"Verified the deck, app picker refresh, window and page edits, and disconnect over {version} / {cipher}.")
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    try:
        run()
    except BaseException:
        # The app logs the exact cause of a pairing failure that its dialog only names.
        print(adb("logcat", "-d", "-s", "bunnyhop:W"), file=sys.stderr)
        raise
