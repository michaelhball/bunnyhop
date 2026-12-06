import json
import threading
import time
import unittest
from unittest.mock import patch

from mac import opencode

FIX = "ses_" + "A" * 26
DOCS = "ses_" + "b" * 26
IDLE = "ses_" + "C" * 26


def service(path):
    """Answer like an OpenCode service where Fix login runs, Docs waits for permission and Notes is idle."""
    return {
        f"/api/session?parentID=null&order=desc&limit={opencode.LIMIT}": [
            {"id": FIX, "title": "Fix login", "location": {"directory": "/work/atlas/"}},
            {"id": DOCS, "title": "Docs", "location": {"directory": "/work/site"}},
            {"id": IDLE, "title": "Fix login", "location": {"directory": "/work/old"}},
            {"id": "ses_child", "title": "Helper", "parentID": FIX},
            {"id": "not a session"},
        ],
        "/api/session/active": {FIX: {"type": "running"}, DOCS: {"type": "running"}, "../bad": {}},
        f"/api/session/{FIX}/permission": [],
        f"/api/session/{FIX}/form": [],
        f"/api/session/{DOCS}/permission": [{"id": "per_1", "action": "shell"}],
    }[path]


class OpenCodeTest(unittest.TestCase):
    def test_service_must_be_running_on_loopback(self):
        records = [({"pid": 1, "url": "http://127.0.0.1:49374", "password": "p"}, True),
                   ({"pid": 1, "url": "http://example.com:49374", "password": "p"}, False),
                   ({"pid": 1, "url": "http://127.0.0.1:49374"}, False)]
        for record, valid in records:
            with patch.object(opencode.Path, "read_text", return_value=json.dumps(record)), \
                 patch.object(opencode.os, "kill"):
                self.assertEqual(bool(opencode.endpoint()), valid)
        with patch.object(opencode.Path, "read_text", return_value=json.dumps(records[0][0])), \
             patch.object(opencode.os, "kill", side_effect=ProcessLookupError):
            self.assertIsNone(opencode.endpoint())

    @patch.object(opencode, "endpoint", return_value=("http://127.0.0.1:1", "Basic x"))
    @patch.object(opencode, "get", side_effect=lambda endpoint, path: service(path))
    def test_sessions_report_running_waiting_and_idle_by_id_and_by_terminal_title(self, get, endpoint):
        self.assertEqual(opencode.recent(), [{"id": FIX, "name": "Fix login", "project": "atlas"},
                                             {"id": DOCS, "name": "Docs", "project": "site"},
                                             {"id": IDLE, "name": "Fix login", "project": "old"}])
        activity = opencode.OpenCodeActivity()
        # Requests answer from the last background read. Read once first.
        activity.refresh()
        self.assertEqual(activity.by_session({FIX, IDLE}), {FIX: "busy", IDLE: "idle"})
        self.assertEqual(activity.by_session(None), {FIX: "busy", DOCS: "waiting", IDLE: "idle"})
        # The most recent session with a shared title owns a terminal showing that title.
        self.assertEqual([activity.by_title(title) for title in
                          ("OC | Fix login", "OC | Docs (opencode)", "OpenCode", "OC | Gone", "vim notes")],
                         ["busy", "waiting", "idle", "idle", None])

    @patch.object(opencode, "endpoint", return_value=("http://127.0.0.1:1", "Basic x"))
    @patch.object(opencode, "get", side_effect=lambda endpoint, path: service(path))
    def test_an_app_window_title_names_the_most_recent_session_with_that_title(self, get, endpoint):
        activity = opencode.OpenCodeActivity()
        activity.refresh()
        self.assertEqual([activity.shown_in_app(title) for title in
                          ("Fix login · OpenCode", "Docs · OpenCode ", "Gone · OpenCode", "OpenCode", "Fix login")],
                         [FIX, DOCS, None, None, None])

    @patch.object(opencode, "endpoint", return_value=("http://127.0.0.1:1", "Basic x"))
    def test_polls_answer_at_once_while_the_service_is_slow(self, endpoint):
        began, finish = threading.Event(), threading.Event()

        def slow(endpoint, path):
            began.set()
            finish.wait(3)
            return service(path)

        activity = opencode.OpenCodeActivity()
        with patch.object(opencode, "get", side_effect=slow):
            self.assertEqual(activity.by_session(None), {})
            self.assertTrue(began.wait(1))
            self.assertEqual(activity.by_title("OC | Fix login"), "idle")
            finish.set()
            deadline = time.monotonic() + 2
            while activity.updating and time.monotonic() < deadline:
                time.sleep(.005)
        self.assertEqual(activity.by_session({FIX}), {FIX: "busy"})

    @patch.object(opencode, "endpoint", return_value=None)
    def test_a_stopped_service_reports_nothing(self, endpoint):
        self.assertEqual(opencode.recent(), [])
        self.assertEqual(opencode.OpenCodeActivity().by_session(None), {})
        self.assertEqual(opencode.OpenCodeActivity().by_title("OC | Fix login"), "idle")


if __name__ == "__main__":
    unittest.main()
