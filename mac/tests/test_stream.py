import http.client
import json
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from mac import api, companion, stream
from mac.tests.stand_in import Client, StandIn, Window

WORK_TAB = "AAAAAAAA-0000-4000-8000-000000000001"
CHAT = "0a1b2c3d-0000-4000-8000-00000000000a"
WINDOW = "/tmux/42-100/$0:@2"
PAGE = {"source": WORK_TAB, "session": "42-100/$0", "live": True, "routes": [WINDOW]}


def work_mac():
    mac = StandIn()
    mac.tmux.sessions = {"$0": "work"}
    mac.tmux.windows = [Window("$0", "@1", 0, "editor", tty="/dev/ttys101"),
                        Window("$0", "@2", 1, "logs", tty="/dev/ttys102")]
    mac.tmux.clients = [Client("/dev/ttys001", "$0", "@1", "501/7")]
    mac.tabs = [{"id": WORK_TAB, "tty": "/dev/ttys001", "name": "tmux", "title": "", "windowId": 1, "tabIndex": 0,
                 "location": "Window 1 · Tab 1"}]
    mac.window_status["@2"] = "waiting"
    return mac


class SubscriptionTest(unittest.TestCase):
    def test_the_mac_reads_closely_only_the_apps_the_buttons_lead_into(self):
        routes = [WINDOW, f"/chat/codex/{CHAT}", "/apps/com.apple.Notes", "/apps/com.brave.Browser/tab_1_2.0_3",
                  "/slack/todos"]
        subscription = stream.Subscription.parse({**PAGE, "routes": routes + ["/nonsense"]})
        self.assertEqual([route for route, _ in subscription.buttons], routes)
        self.assertEqual(subscription.focus_details(), ["app", "com.brave.Browser", "com.googlecode.iterm2",
                                                        "com.openai.codex", "com.tinyspeck.slackmacgap", "tmux"])
        self.assertEqual(stream.Subscription.parse({"routes": ["/apps/com.apple.Notes"]}).focus_details(), ["app"])
        self.assertEqual(stream.Subscription.parse({}).focus_details(), [])
        for invalid in [[], {"source": "tab"}, {"session": "work"}, {"live": "yes"}, {"routes": WINDOW},
                        {"routes": ["/apps/a"] * 97}, {"page": 1}]:
            with self.assertRaises(ValueError, msg=invalid):
                stream.Subscription.parse(invalid)

    def test_changes_carry_the_page_and_focus_whole_and_buttons_by_route(self):
        old = {"page": {"notice": ""}, "focus": ["/a"], "buttons": {"/x": {"status": "busy"}, "/y": {"status": "waiting"}}}
        new = {"page": {"notice": ""}, "focus": ["/b"], "buttons": {"/x": {"status": "busy"}, "/z": {"status": "idle"}}}
        self.assertEqual(stream.changes(old, new), {"focus": ["/b"], "buttons": {"/z": {"status": "idle"}, "/y": None}})
        self.assertEqual(stream.changes(new, new), {})


class StreamTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.mac = work_mac().__enter__()
        self.addCleanup(self.mac.__exit__, None, None, None)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), companion.LANHandler)
        self.server.daemon_threads = True
        self.server.devices = companion.Devices(Path(folder.name, "devices.json"))
        self.server.on_pair = None
        self.token = self.server.devices.redeem(self.server.devices.issue().encode(), "Test phone")
        self.server.deck = self.mac.deck
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        for name, seconds in [("FOCUS_EVERY", .02), ("STATE_EVERY", .1), ("TAP_FOCUS_EVERY", .01),
                              ("HEARTBEAT_EVERY", .5)]:
            timing = patch.object(stream, name, seconds)
            timing.start()
            self.addCleanup(timing.stop)

    def open(self, subscription, token=None):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        self.addCleanup(conn.close)
        conn.request("POST", "/stream", body=json.dumps(subscription),
                     headers={"Authorization": "Bearer " + (token or self.token), "Content-Type": "application/json"})
        return conn.getresponse()

    @staticmethod
    def until(reply, wanted, seconds=2):
        """Read lines until one passes wanted, and return it."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            line = reply.readline()
            if not line:
                raise AssertionError("The stream ended")
            if wanted(change := json.loads(line)):
                return change
        raise AssertionError("No such change arrived")

    def test_a_stream_sends_the_page_then_only_what_changes(self):
        reply = self.open({**PAGE, "routes": [WINDOW, "/apps/com.apple.Notes"]})
        self.assertEqual((reply.status, reply.getheader("Content-Type")), (200, "application/x-ndjson"))
        first = json.loads(reply.readline())
        self.assertEqual(first["macVersion"], api.MAC_VERSION)
        self.assertEqual((first["page"]["sessionKey"], [w["name"] for w in first["page"]["windows"]]),
                         ("42-100/$0", ["editor", "logs"]))
        self.assertEqual(first["buttons"], {WINDOW: {"name": "logs", "agent": "claude", "status": "waiting"}})
        self.assertEqual(first["focus"], [])
        self.mac.window_status["@2"] = "busy"
        # The live page lists the same window, so its page changes too.
        change = self.until(reply, lambda change: "buttons" in change)
        self.assertEqual(change["buttons"], {WINDOW: {"name": "logs", "agent": "claude", "status": "busy"}})
        self.assertEqual([window.get("agentStatus") for window in change["page"]["windows"]], [None, "busy"])
        self.mac.focus_routes[:] = ["/apps/com.apple.Notes"]
        self.assertEqual(self.until(reply, lambda change: change != {}), {"focus": ["/apps/com.apple.Notes"]})
        # A quiet stream sends an empty object now and then, so the phone can tell the Mac is still there.
        self.assertEqual(self.until(reply, lambda change: True, seconds=1), {})

    def test_a_tap_refreshes_every_stream_at_once(self):
        slow = patch.object(stream, "STATE_EVERY", 30)
        slow.start()
        self.addCleanup(slow.stop)
        reply = self.open(PAGE)
        json.loads(reply.readline())
        self.mac.deck.tap(WINDOW, WORK_TAB)
        change = self.until(reply, lambda change: "page" in change, seconds=1)
        self.assertEqual([window["name"] for window in change["page"]["windows"] if window["active"]], ["logs"])

    def test_streams_share_one_read_of_what_is_in_front(self):
        slow = patch.object(stream, "STATE_EVERY", 30)
        slow.start()
        self.addCleanup(slow.stop)
        reads = []  # the details of each focus read the reader makes between full state reads
        real = self.mac.deck.focus_routes

        def focus_routes(details, *read_already):
            if not read_already:
                reads.append(details)
            return real(details, *read_already)
        with patch.object(self.mac.deck, "focus_routes", side_effect=focus_routes):
            work = self.open(PAGE)
            work.readline()
            notes_token = self.server.devices.redeem(self.server.devices.issue().encode(), "Second phone")
            notes = self.open({"routes": ["/apps/com.apple.Notes/item_1"]}, token=notes_token)
            notes.readline()
            self.mac.focus_routes[:] = ["/apps/com.apple.Notes/item_1"]
            for reply in (work, notes):
                self.assertEqual(self.until(reply, lambda change: change != {}), {"focus": ["/apps/com.apple.Notes/item_1"]})
        self.assertIn(["app", "com.apple.Notes", "com.googlecode.iterm2", "tmux"], reads)
        self.assertNotIn(["app", "com.apple.Notes"], reads)

    def test_another_app_coming_to_the_front_is_read_at_once(self):
        for name in ("FOCUS_EVERY", "STATE_EVERY"):
            slow = patch.object(stream, name, 30)
            slow.start()
            self.addCleanup(slow.stop)
        reply = self.open({"routes": ["/apps/com.apple.Notes"]})
        reply.readline()
        self.mac.focus_routes[:] = ["/apps/com.apple.Notes"]
        self.mac.deck.streams.switched()
        self.assertEqual(self.until(reply, lambda change: True, seconds=1), {"focus": ["/apps/com.apple.Notes"]})

    def test_the_reader_stops_with_the_last_stream(self):
        streams = self.mac.deck.streams

        def reader_running(running):
            deadline = time.monotonic() + 2
            while (streams.reader is not None) != running and time.monotonic() < deadline:
                time.sleep(.01)
            return streams.reader is not None
        reply = self.open(PAGE)
        reply.readline()
        self.assertTrue(reader_running(True))
        self.server.devices.revoke()
        self.assertEqual(reply.read(), b"")
        self.assertFalse(reader_running(False))

    def test_a_stream_ends_when_the_phone_opens_another_or_is_disconnected(self):
        first = self.open(PAGE)
        first.readline()
        second = self.open(PAGE)
        second.readline()
        self.assertEqual(first.read(), b"")
        self.server.devices.revoke()
        self.assertEqual(second.read(), b"")

    def test_a_stream_needs_pairing_and_a_subscription_it_can_read(self):
        self.assertEqual(self.open(PAGE, token="wrong").status, 401)
        reply = self.open({**PAGE, "live": "yes"})
        self.assertEqual((reply.status, json.loads(reply.read())), (400, {"error": "Invalid subscription"}))


if __name__ == "__main__":
    unittest.main()
