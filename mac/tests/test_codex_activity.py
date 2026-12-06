import os
import plistlib
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from mac import codex_activity as activity


class CodexActivityTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        env = patch.dict(os.environ, {"CODEX_HOME": str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        self.a, self.b, self.c, self.d, self.e, self.f = [str(UUID(int=n)) for n in range(1, 7)]
        with closing(sqlite3.connect(self.root / "state_5.sqlite")) as db:
            db.execute("CREATE TABLE threads(id TEXT PRIMARY KEY, rollout_path, archived, source, thread_source, name)")
            db.executemany("INSERT INTO threads VALUES (?, ?, ?, 'vscode', ?, 'Same name')", [
                (key, "/rollout/" + key, int(key == self.e), "subagent" if key == self.f else "user")
                for key in (self.a, self.b, self.c, self.d, self.e, self.f)])
            db.commit()
        self.history = self.root / "thread_history_1.sqlite"
        with closing(sqlite3.connect(self.history)) as db:
            db.execute("CREATE TABLE thread_turns(thread_id, turn_id, rollout_ordinal, status, started_at, root_turn_id)")
            db.commit()

    def turn(self, key, seq, status, root=None, started=200):
        with closing(sqlite3.connect(self.history)) as db:
            db.execute("INSERT INTO thread_turns VALUES(?,?,?,?,?,?)", (key, str(seq), seq, status, started, root))
            db.commit()

    def test_latest_user_turn_wins_over_children_and_previous_root_turns(self):
        self.turn(self.a, 1, "inProgress", "1")
        self.turn(self.a, 2, "completed", "2")
        self.turn(self.a, 3, "inProgress", "2")  # a child outlasts the root turn
        self.turn(self.b, 1, "inProgress")
        self.turn(self.c, 1, "interrupted")
        self.turn(self.d, 1, "failed")
        self.turn(self.e, 1, "completed")
        self.turn(self.f, 1, "inProgress")
        with patch.object(activity, "desktop_workers", return_value={20: 100}), \
             patch.object(activity, "open_turn_files", return_value={"/rollout/" + self.b: 100}) as files:
            self.assertEqual(activity.read_activity(None), {self.a: "idle", self.b: "busy", self.c: "idle"})
            files.assert_called_once_with({20: 100}, {"/rollout/" + self.b})
            self.turn(self.b, 2, "completed")
            self.assertEqual(activity.read_activity({self.b}), {self.b: "idle"})
            files.assert_called_once()

    def test_missing_writer_or_a_reopened_old_turn_is_unknown(self):
        self.turn(self.a, 1, "inProgress", started=99)
        self.turn(self.b, 1, "inProgress")
        with patch.object(activity, "desktop_workers", return_value={20: 150}), \
             patch.object(activity, "open_turn_files", return_value={"/rollout/" + self.a: 150}):
            self.assertEqual(activity.read_activity(None), {})
        self.turn(self.b, 2, "completed")
        with patch.object(activity, "desktop_workers", return_value={}):
            self.assertEqual(activity.read_activity({self.b}), {})

    def test_workers_must_belong_to_running_desktop_and_open_the_requested_file(self):
        bundle = self.root / "Codex Test.app/Contents"
        bundle.mkdir(parents=True)
        (bundle / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.openai.codex",
                                                            "CFBundleExecutable": "Codex Test"}))
        worker = str(bundle / "Resources/bin/codex")
        rows = "\n".join(["10 1 01-02:00:00 " + str(bundle / "MacOS/Codex Test"), "11 10 01:00 /helper",
                          "12 11 01:00 " + worker, "13 1 00:45 " + worker, "14 1 00:30 /usr/bin/codex"])
        with patch.object(activity.subprocess, "check_output", return_value=rows), \
             patch.object(activity.time, "time", return_value=200):
            self.assertEqual(activity.desktop_workers(), {12: 140})
        with patch.object(activity.subprocess, "run") as command:
            command.return_value.stdout = "p13\nn/a\np12\nn/b\nn/unrelated\n"
            self.assertEqual(activity.open_turn_files({12: 140}, {"/a", "/b"}), {"/b": 140})

    def test_slow_or_unavailable_metadata_does_not_block_or_leave_a_stale_dot(self):
        cache = activity.CodexActivity()
        began, finish = threading.Event(), threading.Event()

        def slow(_):
            began.set()
            finish.wait(3)
            return {self.a: "busy"}

        with patch.object(activity, "read_activity", side_effect=slow) as read:
            self.assertEqual(cache.snapshot(frozenset()), {})
            read.assert_not_called()
            self.assertEqual(cache.snapshot({self.a}), {})
            self.assertTrue(began.wait(1))
            self.assertEqual(cache.snapshot({self.a}), {})
            finish.set()
            deadline = time.monotonic() + 2
            while cache.updating and time.monotonic() < deadline:
                time.sleep(.005)
            self.assertEqual(cache.snapshot({self.a}), {self.a: "busy"})
        with patch.object(activity, "read_activity", side_effect=sqlite3.OperationalError("schema changed")):
            cache._refresh({self.a})
            self.assertEqual(cache.snapshot({self.a}), {})


    def test_devices_asking_about_different_chats_share_one_read(self):
        cache = activity.CodexActivity()

        def wait():
            deadline = time.monotonic() + 2
            while cache.updating and time.monotonic() < deadline:
                time.sleep(.005)

        with patch.object(activity, "read_activity", side_effect=lambda ids: dict.fromkeys(ids, "idle")) as read:
            cache.snapshot({self.a})
            wait()
            # A second device asks about another chat. The read that follows covers both.
            cache.snapshot({self.b})
            wait()
            self.assertEqual(read.call_args.args[0], {self.a, self.b})
            self.assertEqual(cache.snapshot({self.a}), {self.a: "idle"})
            self.assertEqual(read.call_count, 2)

class CodexTerminalTitleTest(unittest.TestCase):
    def test_reads_the_state_from_the_start_of_the_title(self):
        cases = [("\u280b Fix login redirect | api", "busy"), ("\u28f7 api", "busy"),
                 ("[ ! ] Action Required | Create hello.txt | api", "waiting"),
                 ("[ . ] Action Required | api", "waiting"), ("Fix login redirect | api", "idle"), ("api", "idle"),
                 ("", "idle"), ("\u2800 blank | api", "idle"), ("Notes on [ ! ] Action Required | api", "idle")]
        for title, state in cases:
            with self.subTest(title=title):
                self.assertEqual(activity.terminal_status("codex", title), state)

    def test_ignores_other_programs(self):
        for command in ("fish", "node", "claude", "codex-helper"):
            self.assertIsNone(activity.terminal_status(command, "\u280b busy | api"))
