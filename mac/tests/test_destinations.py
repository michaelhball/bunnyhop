import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

from mac import conversations, slack_targets


class DestinationsTest(unittest.TestCase):
    def test_foreground_chat_rejects_unrelated_duplicate_titles(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"CODEX_HOME": temp}):
            root = Path(temp)
            parent, child, unrelated = (str(UUID(int=n)) for n in (1, 2, 3))
            db = sqlite3.connect(root / "state_5.sqlite")
            self.addCleanup(db.close)
            db.execute("CREATE TABLE threads(id TEXT, attached_thread_parent_id TEXT)")
            db.executemany("INSERT INTO threads VALUES (?,?)", [(parent, None), (child, parent), (unrelated, None)])
            db.commit()
            index = root / "session_index.jsonl"
            def write(ids):
                index.write_text("\n".join(json.dumps({"id": key, "thread_name": "Work"}) for key in ids))
            write([parent, child])
            self.assertEqual(conversations.focused_codex_chat("Work"), parent)
            write([parent, child, unrelated])
            self.assertIsNone(conversations.focused_codex_chat("Work"))
            self.assertIsNone(conversations.focused_codex_chat("Missing"))

    def test_sidebar_membership_and_interleaved_pin_order(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"CODEX_HOME": temp}):
            root = Path(temp)
            ids = [str(UUID(int=n)) for n in range(1, 8)]
            a, b, child, neighbor, other, archived, internal = ids
            db = sqlite3.connect(root / "state_5.sqlite")
            db.execute("create table threads(id, name, cwd, source, archived, thread_source, updated_at, project_id)")
            db.executemany("insert into threads values (?,?,?, 'cli', ?, 'user', ?, ?)",
                           [(key, "duplicate" if key != a else "Guardian review", "/same", int(key == archived), n, None)
                            for n, key in enumerate(ids[:-1])])
            db.execute("insert into threads values (?, 'Guardian review', '', 'subagent', 0,'guardian_review',99,null)", (internal,))
            db.commit(); db.close()
            db = sqlite3.connect(root / ".codex-global-state.sqlite")
            db.execute("create table settings(scope, key, value)")
            settings = {"pinned-thread-ids": [a,b], "pinned-project-ids": ["p"],
                        "local-projects": {"p": {"name": "Bunny project"}},
                        "thread-project-assignments": {child: {"projectKind": "local", "projectId": "p"},
                                                       a: {"projectKind": "local", "projectId": "p"}}}
            db.executemany("insert into settings values ('global',?,?)", [(k,json.dumps(v)) for k,v in settings.items()])
            order = ["codex:thread:local:"+b, "codex:project:p", "codex:thread:local:"+a]
            db.execute("insert into settings values ('electron-owner-atoms:test','unified-sidebar-pinned-order-v1',?)", (json.dumps(order),))
            db.commit(); db.close()
            rows = conversations.recent_codex()
            self.assertEqual([row["id"] for row in rows], [b, child, a, other, neighbor])
            self.assertEqual(rows[1]["pinnedProjectID"], "p")
            self.assertEqual(rows[1]["project"], "Bunny project")
            self.assertEqual(rows[2]["name"], "Guardian review")  # a real user's chosen title

    def test_slack_only_accepts_channel_targets(self):
        team = lambda: "T111"
        for link in ["https://app.slack.com/client/T111/C222", "slack://channel?team=T111&id=C222",
                     "https://example.slack.com/archives/C222/p12345"]:
            self.assertEqual(slack_targets.channel_link(link, team)["route"], "/slack/channel/T111/C222")
        for link in ["https://app.slack.com.evil.test/client/T111/C222", "slack://share-file?team=T111&id=C222",
                     "https://evil@foo.slack.com/archives/C222", "slack://channel?team=T111&id=C222&id=C333"]:
            with self.assertRaises(ValueError):
                slack_targets.channel_link(link, team)
