import unittest
from unittest.mock import patch

from mac import iterm_focus

PLACES = {"A": (7, 0), "B": (7, 1)}


class SessionStatusTest(unittest.TestCase):
    def test_reads_each_session_at_its_place_and_maps_iterm_statuses_to_deck_statuses(self):
        status = iterm_focus.SessionStatus("iterm.js")
        found = {"A": "working", "B": "waiting", "C": "done", "D": "error", "E": "background", "F": "idle", "G": "custom"}
        with patch.object(status.worker, "call", return_value={"statuses": found}) as call:
            self.assertEqual(status._read(PLACES), {"A": "busy", "B": "waiting", "C": "idle", "D": "waiting",
                                                    "E": "busy", "F": "idle"})
        call.assert_called_once_with({"op": "statuses", "places": [["A", 7, 0], ["B", 7, 1]]}, timeout=2)
        with patch.object(status.worker, "call", side_effect=ValueError("iTerm closed")):
            self.assertEqual(status._read(PLACES), {})

    @patch.object(iterm_focus, "Thread")
    def test_snapshot_starts_one_watcher_and_returns_the_latest_read(self, thread):
        status = iterm_focus.SessionStatus("iterm.js")
        self.assertEqual(status.snapshot({}), {})
        self.assertEqual(status.snapshot(PLACES), {})  # Nothing is read yet.
        status.snapshot(PLACES)
        thread.assert_called_once()
        status.statuses, status.read_at = {"A": "busy", "C": "idle"}, iterm_focus.time.monotonic()
        self.assertEqual(status.snapshot(PLACES), {"A": "busy"})

    @patch.object(iterm_focus.time, "sleep")
    def test_watcher_reads_until_phones_stop_asking(self, sleep):
        status = iterm_focus.SessionStatus("iterm.js")
        status.places, status.watching = PLACES, True
        clock = [100.0]
        status.asked_at = clock[0]
        reads = []
        def read(places):
            reads.append(places)
            clock[0] += 1  # Each read and pause moves the clock on by a second.
            return {"A": "busy"}
        with patch.object(iterm_focus.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(status, "_read", side_effect=read), patch.object(status.worker, "close") as close:
            status._watch()
        # Phones last asked at 100. The watcher reads at 100, 101, 102, and 103, then stops after 3 quiet seconds.
        self.assertEqual(len(reads), 4)
        self.assertFalse(status.watching)
        close.assert_called_once()
        self.assertEqual(status.statuses, {"A": "busy"})


if __name__ == "__main__":
    unittest.main()
