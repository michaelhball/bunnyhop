"""Photograph the real Android UI with sample destinations on a disposable emulator.

The screenshots replace the ones in fastlane/metadata/android/en-US/images, which fastlane uploads to the listing.

On a Mac, the script reads app icons through the companion's icon reader and stops the ADB
server when it exits. Start a disposable emulator first, then run from the repository root:
ANDROID_SERIAL=emulator-5554 python3 -m android.tests.capture_listing
"""
import json
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import Mock, patch

from android.tests.lan_smoke import APK, EmulatorLANServer, current_tree, install_saved_layout, present_invite
from android.tests.scanner_smoke import DECK, PACKAGE, adb, tap, wait_for_text
from mac import companion
from mac.iterm_focus import ScriptWorker

SERVER = "42-100"
SESSION = SERVER + "/$0"
BRAVE, SLACK, CODEX = "com.brave.Browser", "com.tinyspeck.slackmacgap", "com.openai.codex"
APPS = {BRAVE: "Brave Browser", "com.apple.iCal": "Calendar", "com.anthropic.claudefordesktop": "Claude",
        CODEX: "Codex", "com.googlecode.iterm2": "iTerm2", "com.apple.mail": "Mail", "com.apple.Notes": "Notes",
        "md.obsidian": "Obsidian", SLACK: "Slack"}
TMUX = [
    ("api server", "node", None), ("auth refactor", "claude", "busy"),
    ("onboarding UI", "claude", "waiting"), ("release notes", "claude", "idle"),
    ("migrations", "claude", "busy"), ("test watch", "pytest", None),
    ("logs", "tail", None), ("docs", "nvim", None),
]
BRAVE_WINDOWS = [("1001", "Pull requests · atlas", "Pull requests"), ("1002", "Sprint board · Q1", "Sprint board"),
                 ("1003", "Design spec · Onboarding", "Design spec"), ("1004", "Analytics · Weekly users", "Analytics"),
                 ("1005", "Staging · atlas web", "Staging site"), ("1006", "API reference · atlas docs", "API docs")]
CHATS = [
    dict(id="67ac21a0-2ca2-4091-888d-5ca03dd3b68a", name="Fix login redirect", project="atlas", pinnedProjectID="atlas"),
    dict(id="5d088c2f-36c5-484e-8cfc-52f250c733f3", name="Speed up CI cache", project="atlas", pinnedProjectID="atlas"),
    dict(id="22e3822a-e0b9-483a-8625-22ea3b97a369", name="Review billing webhooks", project="atlas",
         pinnedProjectID="atlas"),
    dict(id="9803107f-de56-4dde-963b-abe572275069", name="Weekly metrics script", project="analytics", pinned=True),
    dict(id="75187769-ee16-45b8-9d1f-1faa53fe450a", name="Refactor settings screen", project="atlas-mobile"),
    dict(id="357f93fb-56c7-4d5f-9cf4-8408ae8f4ac5", name="Draft API changelog", project="atlas-docs"),
    dict(id="f677c8d5-86ac-421d-a23c-0b94c2bae003", name="Investigate flaky e2e test", project="atlas"),
]
CODEX_STATES = {CHATS[0]["id"]: "busy"}


def tmux_windows():
    rows = []
    for index, (name, command, status) in enumerate(TMUX):
        target = f"$0:@{index}"
        row = dict(target=target, pinRoute=f"/tmux/{SERVER}/{target}", name=name,
                   detail=f"atlas  ·  window {index}  ·  {command}", active=index == 0)
        if status:
            row.update(agentStatus=status, agent="claude")
        rows.append(row)
    return rows


def pages(rows):
    def tmux(index):
        return dict(label=rows[index]["name"], kind="tmux window", route=rows[index]["pinRoute"])

    def brave(index):
        window, _, label = BRAVE_WINDOWS[index]
        return dict(label=label, kind="Brave Browser window", route=f"/apps/{BRAVE}/{window}")

    def slack(label, view):
        return dict(label=label, kind="Slack", route="/slack/" + view)

    def channel(name, channel_id):
        return dict(label=name, kind="Slack channel", route=f"/slack/channel/T02ATLAS9/{channel_id}")

    work = [slack("Unread threads", "unread-threads"), brave(0), tmux(1), tmux(2),
            dict(label=CHATS[0]["name"], kind="Codex chat", route="/chat/codex/" + CHATS[0]["id"]),
            dict(label="Launch plan", kind="Claude chat", route="/chat/claude/a7d218aa-3cd5-4138-a14d-2eb8d849f518"),
            dict(label="Notes", kind="Mac app", route="/apps/com.apple.Notes"),
            dict(label="deploy", kind="iTerm tab", route="/tab/C6A1F0D2-7B3E-4E57-9A64-2E0F1B9D4C11")]
    slack_page = [slack("Unread threads", "unread-threads"), slack("Unread activity", "unread-activity"),
                  slack("To-dos", "todos"), channel("#design", "C04DESIGN"), channel("#launch", "C05LAUNCH"),
                  channel("#releases", "C06RELEASE"), dict(label="Slack", kind="Mac app", route="/apps/" + SLACK)]
    return [dict(title="Work", pins=work),
            dict(title="tmux", liveTmux=True, tmuxSession=SESSION, pins=[]),
            dict(title="Slack", pins=slack_page),
            dict(title="Web", pins=[brave(index) for index in range(len(BRAVE_WINDOWS))])]


def mac_icons():
    # CI reads the icons on a macOS runner and passes them to the Linux emulator job as a file.
    saved = Path("mac-icons.json")
    if saved.exists():
        return json.loads(saved.read_text())
    worker = ScriptWorker(Path("mac/mac_apps.js"))
    try:
        return {app: worker.call({"op": "icon", "app": app}) for app in APPS}
    finally:
        worker.close()


def mac_target(path, listing=False):
    if path == "/apps":
        return {"items": [dict(id=app, name=name, running=True, slackActivity=app == SLACK) for app, name in APPS.items()]}
    if path == "/apps/" + BRAVE:
        return {"items": [dict(id=window, name=title) for window, title, _ in BRAVE_WINDOWS]}
    return {"items": []}


def showing(label):
    adb("shell", "uiautomator", "dump", "/data/local/tmp/bunny-hop-ui.xml")
    return any(label in (node.get("text"), node.get("content-desc")) for node in current_tree().iter("node"))


def close_dialogs():
    for _ in range(4):
        if showing("Settings"):
            return
        adb("shell", "input", "keyevent", "KEYCODE_BACK")
        time.sleep(.4)
    raise AssertionError("A dialog stayed open")


def hold_rotation(rotation):
    # The emulator sometimes drops the rotation lock between screens, so each screenshot checks it first.
    for _ in range(10):
        if f"mCurrentRotation=ROTATION_{int(rotation) * 90}" in adb("shell", "dumpsys", "window", "displays"):
            return
        adb("shell", "wm", "user-rotation", "lock", rotation)
        time.sleep(.5)
    raise AssertionError(f"The emulator did not hold rotation {rotation}")


def capture(folder, rotation, name, *visible):
    hold_rotation(rotation)
    for label in visible:
        wait_for_text(label)
    time.sleep(1)  # Let the window transition finish and the app icons arrive before taking the framebuffer.
    dest = Path("fastlane/metadata/android/en-US/images") / folder
    dest.mkdir(parents=True, exist_ok=True)
    remote = "/data/local/tmp/bunnyhop-listing.png"
    adb("shell", "screencap", "-p", remote)
    adb("pull", remote, str(dest / (name + ".png")))


def add_from_app(app, choice=None):
    tap("Add a button", scroll=True)
    tap("Mac app or window")
    tap(app)
    if choice:
        tap(choice)


def photograph(folder, rotation):
    capture(folder, rotation, "01-work", "Fix login redirect, Codex chat, Codex Working",
            "onboarding UI, tmux window, Claude Needs input")
    tap("tmux")
    capture(folder, rotation, "02-tmux", "auth refactor, atlas  ·  window 1  ·  claude, Claude Working")
    tap("Slack")
    capture(folder, rotation, "03-slack", "Unread activity")
    tap("Web")
    capture(folder, rotation, "04-brave-windows", "Staging site")
    add_from_app("Brave Browser", "Choose a window…")
    capture(folder, rotation, "05-pin-brave-window", "1. Pull requests · atlas")
    close_dialogs()
    tap("Slack")
    add_from_app("Slack")
    capture(folder, rotation, "06-pin-slack-view", "Pin unread threads")
    close_dialogs()
    tap("Work")
    add_from_app("Codex", "Choose a Codex chat…")
    capture(folder, rotation, "07-pin-codex-chat", "Speed up CI cache")
    close_dialogs()
    tap("Settings")
    capture(folder, rotation, "08-dictation", "Press Return after dictation")
    close_dialogs()


def run():
    assert adb("shell", "getprop", "ro.kernel.qemu") == "1"
    adb("install", "-r", APK)
    adb("shell", "settings", "put", "global", "sysui_demo_allowed", "1")
    # Some emulator images add their own network icons beside the demo Wi-Fi icon.
    adb("shell", "settings", "put", "secure", "icon_blacklist", "mobile,ethernet,airplane,satellite,vpn")
    for command in ["enter", "clock --es hhmm 0941", "battery --es level 100 --es plugged false",
                    "network --es wifi show --es level 4 --es fully true", "network --es mobile hide",
                    "notifications --es visible false"]:
        adb("shell", "am broadcast -a com.android.systemui.demo -e command " + command)
    rows = tmux_windows()
    icons = mac_icons()
    deck = Mock()
    deck.action_lock = threading.Lock()
    # The fixture's buttons never date from before a restart.
    deck.follow_restart.side_effect = lambda path, source, session: (path, source, session)
    deck.state.return_value = dict(windows=rows, pinWindows=rows, sessionKey=SESSION, dictationControl=True, notice="")
    deck.mac_target.side_effect = mac_target
    deck.mac_apps.call.side_effect = lambda request: icons[request["app"]]
    deck.codex.snapshot.side_effect = lambda wanted: {key: state for key, state in CODEX_STATES.items()
                                                      if wanted is None or key in wanted}
    chats = [{"pinned": False, **chat} for chat in CHATS]
    with tempfile.TemporaryDirectory() as temp, patch("mac.conversations.recent_codex", return_value=chats):
        root = Path(temp)
        ctx, fingerprint = companion.identity(root)
        devices = companion.Devices(root / "phones")
        with EmulatorLANServer(("127.0.0.1", 0), ctx, devices, deck) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                # The framebuffer and logical density change on-device, so Android reflows
                # the controls for each size. A screenshot is never enlarged into a tablet.
                for folder, density, rotation in [("phoneScreenshots", "420", "0"), ("sevenInchScreenshots", "280", "0"),
                                                  ("tenInchScreenshots", "208", "1")]:
                    adb("shell", "pm", "clear", PACKAGE)
                    adb("shell", "wm", "size", "1080x1920")
                    adb("shell", "wm", "density", density)
                    adb("shell", "wm", "user-rotation", "lock", rotation)
                    adb("shell", "am", "start", "-n", DECK)
                    wait_for_text("Pair your Mac")
                    install_saved_layout(dict(deckPages=pages(rows), currentPage=0, layoutVersion=3))
                    present_invite(server.server_port, fingerprint, devices.issue())
                    wait_for_text("Connected to Mac")
                    photograph(folder, rotation)
                    devices.revoke()
            finally:
                server.shutdown()
                thread.join()
                adb("shell", "am broadcast -a com.android.systemui.demo -e command exit")
                for command in [("wm", "size", "reset"), ("wm", "density", "reset"), ("wm", "user-rotation", "free"),
                                ("settings", "delete", "secure", "icon_blacklist"),
                                ("settings", "put", "global", "sysui_demo_allowed", "0")]:
                    adb("shell", *command)


if __name__ == "__main__":
    run()
