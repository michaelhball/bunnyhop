#!/usr/bin/env python3
"""Build and test on a disposable, unpaired iOS simulator with a temporary TLS companion."""
import argparse
import os
import re
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from urllib.parse import urlencode
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mac import companion
from mac.dictation import Dictation

WORK = ("11111111-1111-4111-8111-111111111111", "741-900/$0", "$0:@1", "Work")
PERSONAL = ("22222222-2222-4222-8222-222222222222", "741-900/$1", "$1:@2", "Personal")
TARGET = "/tmux/741-900/" + PERSONAL[2]
COMPLETE = "Fixture hop then dictate complete."
FIRST_APP = "/apps/org.example.Notes"
CHAT = "cafecafe-1111-4111-8111-0123456789ab"
CHAT_ROUTE = "/chat/codex/" + CHAT
SESSION = "c0dec0de-2222-4222-8222-0123456789ab"
TAB = "7ab7ab7a-3333-4333-8333-0123456789ab"
OPENCODE = "ses_" + "Op3nC0de" * 3 + "Ab"
MIC = re.compile(r"/mic/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})/(start|start-send|keep|stop|finish)")


class FixtureDeck:
    @staticmethod
    def follow_restart(path, source, session):
        # The fixture's buttons never date from before a restart.
        return path, source, session

    def __init__(self):
        self.lock = threading.Lock()
        self.action_lock = threading.Lock()
        self.actions = []
        self.selections = set()
        self.app_taps = 0
        # Whether a recording started after the window hop, as an immediate Dictate tap must.
        self.dictated_after_hop = False
        self.chat_taps = 0
        self.old_focus_samples = 0
        self.record_events = []
        self.dictation = Dictation(self.record_events.append, self.record_events.append)
        self.window_name = "Other window"
        self.offline = False
        self.stale_window = False
        self.renames = 0
        self.codex = SimpleNamespace(snapshot=self.chat_states)
        self.opencode = SimpleNamespace(by_session=self.opencode_states)

    def chat_states(self, wanted):
        assert wanted == {CHAT}
        with self.lock:
            return {CHAT: "idle" if self.actions or self.chat_taps else "busy"}

    def claude_code_activity(self, wanted):
        assert wanted == {SESSION}
        return {SESSION: "waiting"}

    def opencode_states(self, wanted):
        assert wanted == {OPENCODE}
        return {OPENCODE: "busy"}

    def tab_activity(self, wanted):
        assert wanted == {TAB}
        return {TAB: {"status": "busy", "agent": "program", "program": "python3"}}

    def mac_target(self, path, listing=False):
        assert path == "/apps" and listing
        return {"items": [{"id": "org.example.Notes", "name": "Notes", "running": True},
                          {"id": "org.example.Closed", "name": "Closed app", "running": False},
                          {"id": "com.openai.codex", "name": "Codex", "running": True}]}

    def discover_tabs(self):
        return {"tabs": [
            {"id": tab, "name": label, "location": "Fixture", "sessionName": label,
             "sessionKey": session, "tmux": True}
            for tab, session, _, label in (WORK, PERSONAL)
        ]}

    def focus_routes(self, details):
        with self.lock:
            if self.chat_taps and self.old_focus_samples == 0:
                return [CHAT_ROUTE]
            if self.old_focus_samples:
                self.old_focus_samples -= 1
        return [TARGET] if details and "com.googlecode.iterm2" in details else []

    def state(self, source, session, focus=None):
        selected = next((item for item in (WORK, PERSONAL) if (source, session) == item[:2]), None)
        with self.lock:
            self.selections.add((source, session))
            done = self.actions == [(TARGET, *PERSONAL[:2])] and self.dictated_after_hop
        if selected is None and (source, session) not in ((None, "auto"), (None, None)):
            raise ValueError("Unexpected session headers in fixture.")
        return {
            "windows": ([{"target": selected[2], "pinRoute": "/tmux/741-900/" + selected[2],
                          "name": selected[3] + " window", "detail": "Fixture window", "active": True}]
                        if selected else []),
            "focusRoutes": self.focus_routes(focus),
            "dictationControl": True,
            "pinWindows": [{"pinRoute": TARGET, "name": self.window_name, "agentStatus": "waiting", "agent": "claude"}],
            "sessionKey": selected[1] if selected else None,
            "notice": COMPLETE if done else "",
        }

    def rename_window(self, target, name, source, server, session):
        assert (target, source, server, session) == (PERSONAL[2], PERSONAL[0], "741-900", PERSONAL[1])
        with self.lock:
            self.renames += 1
            if self.stale_window:
                raise ValueError("This window has closed.")
            self.window_name = name
            return name

    def action(self, path, source, session):
        with self.lock:
            if path == CHAT_ROUTE:
                assert (source, session) == (None, None)
                self.chat_taps += 1
                self.old_focus_samples = 2
                return
            if match := MIC.fullmatch(path):
                assert (source, session) == (None, None)
                if match[2] in ("start", "start-send"):
                    self.dictated_after_hop = self.actions == [(TARGET, *PERSONAL[:2])]
                self.dictation.command(match[1], match[2])
                return
            if path == FIRST_APP:
                assert (source, session) == (None, None)
                self.app_taps += 1
                if self.app_taps == 1:
                    raise ValueError("Open Notes on your Mac and try again.")
                return
            self.actions.append((path, source, session))
            if self.actions != [(TARGET, *PERSONAL[:2])][:len(self.actions)]:
                raise ValueError("Unexpected action order or source headers in the simulator fixture.")


class LocalHandler(companion.LANHandler):
    """Keep the live protocol and restrict the fixture to synthetic, non-operating-system actions."""
    def do_GET(self):
        if self.path in {"/chats/codex", "/fixture/events"}:
            if not self.authorized():
                return self.reply(401, {"error": "Connect the test phone."})
            if self.path == "/chats/codex":
                return self.reply(200, {"items": [{"id": CHAT, "name": "Design review", "pinned": True, "project": "QA"}]})
            with self.server.deck.lock:
                return self.reply(200, {"recording": list(self.server.deck.record_events), "renames": self.server.deck.renames})
        if self.path in {"/state", "/focus"} and self.server.deck.offline:
            return self.reply(503, {"error": "Test connection unavailable."})
        if self.path not in {"/state", "/focus", "/tabs", "/apps"}:
            self.close_connection = True
            return self.reply(404, {"error": "Unsupported fixture route."})
        return super().do_GET()

    def do_POST(self):
        if self.path in {"/fixture/offline", "/fixture/online", "/fixture/stale", "/fixture/restore", "/fixture/revoke"}:
            if not self.authorized():
                return self.reply(401, {"error": "Connect the test phone."})
            if self.path == "/fixture/revoke":
                self.server.devices.revoke()
                return self.reply(200, {"invite": self.server.devices.issue()})
            if self.path in {"/fixture/stale", "/fixture/restore"}:
                self.server.deck.stale_window = self.path.endswith("/stale")
            else:
                self.server.deck.offline = self.path.endswith("/offline")
            return self.reply(200, {})
        if self.path not in {"/pair", TARGET, TARGET + "/rename", FIRST_APP, CHAT_ROUTE} and not MIC.fullmatch(self.path):
            self.close_connection = True
            return self.reply(404, {"error": "Unsupported fixture route."})
        if self.path == "/pair":
            self.server.pair_attempts.append(bool(
                self.headers.get("X-Bunny-Hop-Model") == self.server.expected_model
                and self.headers.get("X-Bunny-Hop-Device-Name") and self.model()
            ))
        return super().do_POST()


class LocalServer(companion.LANServer):
    def __init__(self, address, context, devices, deck, expected_model):
        super().__init__(address, context, devices, deck)
        self.expected_model = expected_model
        self.RequestHandlerClass = LocalHandler
        self.pair_attempts = []
        self.waiting_since = time.monotonic()

    def verify_request(self, request, address):
        if address[0] != self.server_address[0]:
            return False
        # The synthetic QR must be in XCTest's environment before it launches.
        # Start its normal lifetime when the simulator first contacts the fixture.
        if self.waiting_since is not None:
            with self.devices.lock:
                self.devices.deadline += time.monotonic() - self.waiting_since
                self.waiting_since = None
        return True


@contextmanager
def temporary_companion(address, expected_model):
    with tempfile.TemporaryDirectory(prefix="bunnyhop-iphone-") as directory:
        root = Path(directory)
        ctx, fingerprint = companion.identity(root)
        devices = companion.Devices(root / "phones.json")
        invite = devices.issue()
        with LocalServer((address, 0), ctx, devices, FixtureDeck(), expected_model) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                link = "bunnyhop://pair?" + urlencode({"host": address, "port": server.server_port,
                                                       "fp": fingerprint, "invite": invite})
                yield server, link
            finally:
                server.shutdown()
                worker.join()
                server.deck.dictation.close()


def run(device, derived, skip_build):
    args = ["xcodebuild", "-project", str(ROOT / "ios/BunnyHop.xcodeproj"), "-scheme", "BunnyHop",
            "-destination", f"platform=iOS Simulator,id={device}", "-derivedDataPath", str(derived),
            "-parallel-testing-enabled", "NO"]
    # Let the disposable simulator boot while Xcode builds the test products.
    with subprocess.Popen(["xcrun", "simctl", "bootstatus", device, "-b"]) as boot:
        if not skip_build:
            subprocess.run(args + ["-quiet", "build-for-testing"], check=True)
        if boot.wait() != 0:
            raise RuntimeError("The simulator could not boot.")
    addresses = companion.current_addresses()
    if not addresses:
        raise RuntimeError("The simulator fixture needs one active local Ethernet or Wi-Fi IPv4 address.")
    address = min(addresses, key=lambda ip: (addresses[ip] != "en0", addresses[ip], ip))
    identifier = subprocess.check_output(["xcrun", "simctl", "getenv", device, "SIMULATOR_MODEL_IDENTIFIER"], text=True)
    family = "iPad" if identifier.startswith("iPad") else "iPhone"
    # Keep the pairing identities independent. One XCTest session avoids paying
    # the simulator/test-manager startup and shutdown cost twice per CI run.
    with (temporary_companion(address, family) as (model, model_link), temporary_companion(address, family) as (ui, ui_link),
          temporary_companion(address, family) as (recovery, recovery_link),
          temporary_companion(address, family) as (_, second_mac_link)):
        env = dict(os.environ, TEST_RUNNER_BUNNYHOP_FIXTURE_INVITE=model_link,
                   TEST_RUNNER_BUNNYHOP_UI_INVITE=ui_link, TEST_RUNNER_BUNNYHOP_RECOVERY_INVITE=recovery_link,
                   TEST_RUNNER_BUNNYHOP_SECOND_MAC_INVITE=second_mac_link)
        subprocess.run(args + ["test-without-building"], env=env, check=True)
        if model.pair_attempts != [True, True] or not model.devices.status()["devices"]:
            raise RuntimeError("Expected one pairing and one replayed-invite rejection after checking the wrong certificate.")
        if model.deck.actions != [(TARGET, *PERSONAL[:2])] or not model.deck.dictated_after_hop:
            raise RuntimeError("The simulator did not send the expected authenticated hop and microphone commands.")
        if not {WORK[:2], PERSONAL[:2]} <= model.deck.selections:
            raise RuntimeError("The simulator did not verify both page and pin session headers.")
        if recovery.pair_attempts != [True, True] or recovery.deck.renames != 2 or recovery.deck.actions:
            raise RuntimeError("The offline, stale-window and re-pair checks did not exercise the expected requests.")
        if ui.deck.record_events != ["start", "stop", "prepareSend", "start", "dictationSend"]:
            raise RuntimeError(f"Unexpected Mac recording actions for tap and hold: {ui.deck.record_events!r}")
        if ui.pair_attempts != [True] or ui.deck.app_taps != 2 or ui.deck.chat_taps != 1 or ui.deck.actions:
            raise RuntimeError("Expected one UI pairing, one rejected first hop, and one successful retry.")
    print("Verified first-hop onboarding, pinned TLS, Keychain restore, independent sessions, and ordered hop/dictate.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", required=True, type=UUID, help="UDID of a disposable, unpaired iOS simulator")
    parser.add_argument("--derived-data", type=Path, default=ROOT / "build/ios-simulator")
    parser.add_argument("--skip-build", action="store_true", help="use an existing build-for-testing from this checkout")
    options = parser.parse_args()
    run(str(options.device).upper(), options.derived_data.resolve(), options.skip_build)
