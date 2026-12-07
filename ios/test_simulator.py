#!/usr/bin/env python3
"""Build and test on a disposable, unpaired iOS simulator with a temporary TLS companion."""
import argparse
import os
import platform
import re
import shutil
import socket
import ssl
from datetime import datetime
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mac import companion
from mac.tests.stand_in import Client, StandIn, Window, serving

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


def tab(tab_id, tty, index):
    return {"id": tab_id, "tty": tty, "name": "zsh", "title": "", "windowId": 1, "tabIndex": index,
            "location": f"Window 1 · Tab {index + 1}"}


class SimulatorMac(StandIn):
    """The stand-in Mac in the state the simulator tests expect, with the checks and switches their scenarios use.
    The real Deck answers every request, so the replies have the shape the real Mac sends."""

    def __init__(self):
        super().__init__("iTerm")
        self.tmux.server = "741-900"
        self.tmux.sessions = {"$0": "Work", "$1": "Personal"}
        self.tmux.windows = [Window("$0", "@1", 0, "Work window", tty="/dev/ttys901"),
                             Window("$1", "@2", 0, "Other window", tty="/dev/ttys902")]
        self.tmux.clients = [Client("/dev/ttys801", "$0", "@1", "801/1"), Client("/dev/ttys802", "$1", "@2", "802/1")]
        self.tabs = [tab(WORK[0], "/dev/ttys801", 0), tab(PERSONAL[0], "/dev/ttys802", 1), tab(TAB, "/dev/ttys803", 2)]
        self.programs["/dev/ttys803"] = "python3"
        self.window_status["@2"] = "waiting"
        self.sessions[SESSION] = "waiting"
        self.opencode[OPENCODE] = "busy"
        self.apps = [{"id": "org.example.Notes", "name": "Notes", "running": True},
                     {"id": "org.example.Closed", "name": "Closed app", "running": False},
                     {"id": "com.openai.codex", "name": "Codex", "running": True}]
        self.actions, self.selections = [], set()
        self.app_taps = self.chat_taps = self.old_focus_samples = self.renames = 0
        # Whether a recording started after the window hop, as an immediate Dictate tap must.
        self.dictated_after_hop = False
        self.offline = self.stale_window = False
        deck = self.deck
        deck.codex.snapshot = self.chat_states
        self.real_state, deck.state = deck.state, self.state
        deck.tap.side_effect = self.action
        self.real_rename = deck.rename._mock_wraps
        deck.rename.side_effect = self.rename

    def chat_states(self, wanted):
        assert wanted == {CHAT}
        with self.lock:
            return {CHAT: "idle" if self.actions or self.chat_taps else "busy"}

    def front(self, request, timeout=None):
        """The Mac's front window: iTerm showing the Personal session, or the Codex chat once its old focus is gone."""
        with self.lock:
            if self.chat_taps and self.old_focus_samples == 0:
                return {"routes": [CHAT_ROUTE]}
            if self.old_focus_samples:
                self.old_focus_samples -= 1
        return {"routes": [], "tty": "/dev/ttys802"} if "com.googlecode.iterm2" in request["details"] else {"routes": []}

    def state(self, source=None, session="auto", focus=None):
        with self.lock:
            self.selections.add((source, session))
            done = self.actions == [(TARGET, PERSONAL[0])] and self.dictated_after_hop
        if (source, session) not in (WORK[:2], PERSONAL[:2], (None, "auto")):
            raise ValueError("Unexpected session headers in fixture.")
        state = self.real_state(source, session, focus)
        if done:
            state["notice"] = COMPLETE
        return state

    def rename(self, route, name, source):
        assert (route, source) == (TARGET + "/rename", PERSONAL[0])
        with self.lock:
            self.renames += 1
            if self.stale_window:
                raise ValueError("This window has closed.")
        return self.real_rename(route, name, source)

    def action(self, path, source):
        with self.lock:
            if path == CHAT_ROUTE:
                assert source is None
                self.chat_taps += 1
                self.old_focus_samples = 2
            elif match := MIC.fullmatch(path):
                assert source is None
                if match[2] in ("start", "start-send"):
                    self.dictated_after_hop = self.actions == [(TARGET, PERSONAL[0])]
            elif path == FIRST_APP:
                assert source is None
                self.app_taps += 1
                if self.app_taps == 1:
                    raise ValueError("Open Notes on your Mac and try again.")
            else:
                self.actions.append((path, source))
                if self.actions != [(TARGET, PERSONAL[0])][:len(self.actions)]:
                    raise ValueError("Unexpected action order or source headers in the simulator fixture.")
        return self.deck.tap._mock_wraps(path, source)


class LocalHandler(companion.LANHandler):
    """Keep the live protocol and restrict the fixture to synthetic, non-operating-system actions."""
    def parse_request(self):
        self.started = time.monotonic()
        return super().parse_request()

    def log_request(self, code="-", size="-"):
        # CI keeps this log, so a failed run shows the requests the simulator sent, their status, and their duration.
        # Polls repeat several times a second, so the log keeps only the polls that failed or took a second or more.
        took = time.monotonic() - self.started
        if self.path in {"/state", "/focus"} and code == 200 and took < 1:
            return
        note(self.server.label, f"{self.command} {self.path} {code} in {took * 1000:.0f} ms")

    def do_GET(self):
        if self.path in {"/chats/codex", "/fixture/events"}:
            if not self.authorized():
                return self.reply(401, {"error": "Connect the test phone."})
            if self.path == "/chats/codex":
                return self.reply(200, {"items": [{"id": CHAT, "name": "Design review", "pinned": True, "project": "QA"}]})
            with self.server.mac.lock:
                return self.reply(200, {"recording": list(self.server.mac.recordings), "renames": self.server.mac.renames})
        if self.path in {"/state", "/focus"} and self.server.mac.offline:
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
                self.server.mac.stale_window = self.path.endswith("/stale")
            else:
                self.server.mac.offline = self.path.endswith("/offline")
                if self.server.mac.offline:
                    self.end_streams()
            return self.reply(200, {})
        if self.path == "/stream" and self.server.mac.offline:
            self.close_connection = True
            return self.reply(503, {"error": "Test connection unavailable."})
        if self.path not in {"/pair", "/stream", TARGET, TARGET + "/rename", FIRST_APP, CHAT_ROUTE} \
                and not MIC.fullmatch(self.path):
            self.close_connection = True
            return self.reply(404, {"error": "Unsupported fixture route."})
        if self.path == "/pair":
            self.server.pair_attempts.append(bool(
                self.headers.get("X-Bunny-Hop-Model") == self.server.expected_model
                and self.headers.get("X-Bunny-Hop-Device-Name") and self.model()
            ))
        return super().do_POST()


    def serve_stream(self, subscription):
        with self.server.streams_lock:
            self.server.streams.add(self.connection)
        try:
            super().serve_stream(subscription)
        finally:
            with self.server.streams_lock:
                self.server.streams.discard(self.connection)

    def end_streams(self):
        """Close the open streams, as a Mac that has become unreachable."""
        with self.server.streams_lock:
            for connection in list(self.server.streams):
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass


def note(label, text):
    print(f"{datetime.now():%H:%M:%S.%f}"[:-3] + f" {label} Mac: {text}", file=sys.stderr, flush=True)


class LoggedTLS:
    """The companion's TLS identity, logging each handshake that fails or takes a second or more.

    The companion closes a connection whose handshake fails without answering it, so without this log a failed run
    cannot tell a simulator that never connected from one whose handshake stalled.
    """
    def __init__(self, context, label):
        self.context, self.label = context, label

    def wrap_socket(self, sock, server_side):
        started = time.monotonic()
        try:
            tls = self.context.wrap_socket(sock, server_side=server_side)
        except (OSError, ssl.SSLError) as error:
            note(self.label, f"TLS handshake failed after {(time.monotonic() - started) * 1000:.0f} ms: {error!r}")
            raise
        if (took := time.monotonic() - started) >= 1:
            note(self.label, f"TLS handshake took {took * 1000:.0f} ms")
        return tls


class LocalServer(companion.LANServer):
    def __init__(self, address, context, devices, mac, expected_model, label):
        super().__init__(address, LoggedTLS(context, label), devices, mac.deck)
        self.mac, self.label = mac, label
        self.expected_model = expected_model
        self.RequestHandlerClass = LocalHandler
        self.pair_attempts = []
        self.streams, self.streams_lock = set(), threading.Lock()   # the sockets of the open streams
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
def temporary_companion(address, expected_model, label):
    with tempfile.TemporaryDirectory(prefix="bunnyhop-iphone-") as directory:
        root = Path(directory)
        ctx, fingerprint = companion.identity(root)
        devices = companion.Devices(root / "phones.json")
        invite = devices.issue()
        with SimulatorMac() as mac, serving(LocalServer((address, 0), ctx, devices, mac, expected_model, label)) as server:
            yield server, companion.pairing_link(address, server.server_port, fingerprint, invite)


def build(args, log):
    """Build the test products without Xcode's code index, which the tests do not use. The full build log goes to a
    file. The run prints the build's warnings and errors and Xcode's summary of where the build spent its time."""
    log.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with log.open("w") as output:
        result = subprocess.run(args, stdout=output, stderr=subprocess.STDOUT)
    lines = log.read_text(errors="replace").splitlines()
    for line in dict.fromkeys(line for line in lines if ": warning: " in line or ": error: " in line):
        print(line)
    if "Build Timing Summary" in lines:
        print("\n".join(line for line in lines[lines.index("Build Timing Summary"):] if " | " in line))
    print(f"The build took {time.monotonic() - started:.0f} s. Its full log is {log}.", flush=True)
    if result.returncode:
        print("\n".join(lines[-60:]))
        raise subprocess.CalledProcessError(result.returncode, args)


def run(device, derived, skip_build, results=None):
    args = ["xcodebuild", "-project", str(ROOT / "ios/BunnyHop.xcodeproj"), "-scheme", "BunnyHop",
            "-derivedDataPath", str(derived)]
    # Let the disposable simulator boot while Xcode builds the test products. Xcode waits for a booting simulator
    # before it builds for that simulator, so the build names any simulator of this Mac's architecture instead.
    with subprocess.Popen(["xcrun", "simctl", "bootstatus", device, "-b"], stdout=subprocess.DEVNULL) as boot:
        if not skip_build:
            build(args + ["-destination", "generic/platform=iOS Simulator", f"ARCHS={platform.machine()}",
                          "COMPILER_INDEX_STORE_ENABLE=NO", "-showBuildTimingSummary", "build-for-testing"],
                  derived / "build.log")
        if boot.wait() != 0:
            raise RuntimeError("The simulator could not boot.")
    args += ["-destination", f"platform=iOS Simulator,id={device}", "-parallel-testing-enabled", "NO"]
    addresses = companion.current_addresses()
    if not addresses:
        raise RuntimeError("The simulator fixture needs one active local Ethernet or Wi-Fi IPv4 address.")
    address = min(addresses, key=lambda ip: (addresses[ip] != "en0", addresses[ip], ip))
    identifier = subprocess.check_output(["xcrun", "simctl", "getenv", device, "SIMULATOR_MODEL_IDENTIFIER"], text=True)
    family = "iPad" if identifier.startswith("iPad") else "iPhone"
    # Keep the pairing identities independent. One XCTest session avoids paying
    # the simulator/test-manager startup and shutdown cost twice per CI run.
    with (temporary_companion(address, family, "model") as (model, model_link),
          temporary_companion(address, family, "UI") as (ui, ui_link),
          temporary_companion(address, family, "recovery") as (recovery, recovery_link),
          temporary_companion(address, family, "second") as (_, second_mac_link)):
        env = dict(os.environ, TEST_RUNNER_BUNNYHOP_FIXTURE_INVITE=model_link,
                   TEST_RUNNER_BUNNYHOP_UI_INVITE=ui_link, TEST_RUNNER_BUNNYHOP_RECOVERY_INVITE=recovery_link,
                   TEST_RUNNER_BUNNYHOP_SECOND_MAC_INVITE=second_mac_link)
        if results:
            # XCTest keeps a screenshot of each failure in the result bundle.
            shutil.rmtree(results, ignore_errors=True)
            args += ["-resultBundlePath", str(results)]
        subprocess.run(args + ["test-without-building"], env=env, check=True)
        if model.pair_attempts != [True, True] or not model.devices.status()["devices"]:
            raise RuntimeError("Expected one pairing and one replayed-invite rejection after checking the wrong certificate.")
        if model.mac.actions != [(TARGET, PERSONAL[0])] or not model.mac.dictated_after_hop:
            raise RuntimeError("The simulator did not send the expected authenticated hop and microphone commands.")
        if not {WORK[:2], PERSONAL[:2]} <= model.mac.selections:
            raise RuntimeError("The simulator did not verify both page and pin session headers.")
        if recovery.pair_attempts != [True, True] or recovery.mac.renames != 2 or recovery.mac.actions:
            raise RuntimeError("The offline, stale-window and re-pair checks did not exercise the expected requests.")
        if ui.mac.recordings != ["start", "stop", "prepareSend", "start", "dictationSend"]:
            raise RuntimeError(f"Unexpected Mac recording actions for tap and hold: {ui.mac.recordings!r}")
        if ui.pair_attempts != [True] or ui.mac.app_taps != 2 or ui.mac.chat_taps != 1 or ui.mac.actions:
            raise RuntimeError("Expected one UI pairing, one rejected first hop, and one successful retry.")
    print("Verified first-hop onboarding, pinned TLS, Keychain restore, independent sessions, and ordered hop/dictate.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", required=True, type=UUID, help="UDID of a disposable, unpaired iOS simulator")
    parser.add_argument("--derived-data", type=Path, default=ROOT / "build/ios-simulator")
    parser.add_argument("--skip-build", action="store_true", help="use an existing build-for-testing from this checkout")
    parser.add_argument("--result-bundle", type=Path, help="where xcodebuild writes the test results, with failure screenshots")
    options = parser.parse_args()
    run(str(options.device).upper(), options.derived_data.resolve(), options.skip_build,
        options.result_bundle.resolve() if options.result_bundle else None)
