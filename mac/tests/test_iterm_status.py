import unittest
from unittest.mock import patch

from mac import iterm_focus


class SessionStatusTest(unittest.TestCase):
    @patch.object(iterm_focus.time, "monotonic", return_value=100)
    @patch.object(iterm_focus, "Thread")
    def test_reads_in_the_background_and_maps_iterm_statuses_to_deck_statuses(self, thread, clock):
        status = iterm_focus.SessionStatus("iterm.js")
        found = {"A": "working", "B": "waiting", "C": "done", "D": "error", "E": "background", "F": "idle", "G": "custom"}
        with patch.object(status.worker, "call", return_value={"statuses": found}) as call:
            self.assertEqual(status.snapshot(["A", "B"]), {})  # Nothing is read yet.
            thread.assert_called_once()
            status._read(*thread.call_args.kwargs["args"])
            call.assert_called_once_with({"op": "statuses", "ids": ["A", "B"]}, timeout=2)
        self.assertEqual(status.statuses, {"A": "busy", "B": "waiting", "C": "idle", "D": "waiting", "E": "busy",
                                           "F": "idle"})
        self.assertEqual(status.snapshot(["A", "C"]), {"A": "busy", "C": "idle"})
        self.assertEqual(thread.call_count, 2)  # C was not part of the last read.
        status.reading = False
        status.ids = frozenset("ABC")
        thread.reset_mock()
        status.snapshot(["A"])
        thread.assert_not_called()  # Read less than a second ago.
        self.assertEqual(status.snapshot([]), {})

    @patch.object(iterm_focus, "Thread")
    def test_a_closed_or_older_iterm_reports_no_status(self, thread):
        status = iterm_focus.SessionStatus("iterm.js")
        with patch.object(status.worker, "call", side_effect=ValueError("iTerm closed")):
            status._read(frozenset("A"))
        self.assertEqual(status.statuses, {})
        self.assertFalse(status.reading)


if __name__ == "__main__":
    unittest.main()
