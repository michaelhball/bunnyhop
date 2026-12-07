import http.client
import json
import plistlib
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from contextlib import closing
from pathlib import Path

from mac import api
from mac import bunny_hop as bridge
from mac import commands, iterm_tabs, targets, tmux
from mac.iterm_focus import MissingTarget
from mac import companion


class BridgeTest(unittest.TestCase):
    def setUp(self):
        # The companion's own handler checks each request against a device paired with a real invite.
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), companion.LANHandler)
        self.server.devices = companion.Devices(Path(folder.name, "devices.json"))
        self.server.on_pair = None
        self.token = self.server.devices.redeem(self.server.devices.issue().encode(), "Test phone")
        self.server.deck = bridge.Deck("Terminal")
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def send(self, method, route, token=None, body=None, headers=None):
        token = self.token if token is None else token
        with closing(http.client.HTTPConnection(*self.server.server_address, timeout=3)) as conn:
            conn.request(method, route, body=body, headers={"Authorization": "Bearer " + token, **(headers or {})})
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read())

    def test_focus_poll_requires_pairing_and_skips_unrelated_state(self):
        deck = self.server.deck
        with patch.object(deck, "foreground", return_value=(["/apps/demo"], None, {})) as observe, \
             patch.object(deck, "state") as state, patch.object(tmux, "clients") as clients:
            self.assertEqual(self.send("GET", "/focus", token="wrong")[0], 401)
            observe.assert_not_called()
            self.assertEqual(self.send("GET", "/focus", headers={"X-Bunny-Hop-Focus": "app"}),
                             (200, {"focusRoutes": ["/apps/demo"]}))
            state.assert_not_called()
            clients.assert_not_called()

    @patch.object(commands, "run")
    def test_focus_uses_front_iterm_client_even_when_page_displays_another_session(self, run):
        deck = self.server.deck
        run.return_value = ("client\t/dev/a\t$1:@1\t11/1\t41-100\n"
                            "client\t/dev/b\t$2:@6\t12/1\t41-100")
        with patch.object(deck, "foreground", return_value=(["/tab/example"], "/dev/b", {})):
            state = deck.state(session="41-100/$1", focus=["com.googlecode.iterm2"])
        self.assertEqual(state["focusRoutes"], ["/tmux/41-100/$2:@6", "/tab/example"])
        self.assertNotIn("focusRoutes", deck.state(session="auto"))

    @patch.object(commands, "run")
    def test_pairing_required_before_actions(self, run):
        self.assertEqual(self.send("POST", "/slack/todos", "wrong")[0], 401)
        self.assertEqual(self.send("POST", "/window/invalid")[0], 400)
        run.assert_not_called()

    def test_slack_unread_buttons_only_accept_supported_destinations(self):
        with patch.object(self.server.deck.mac_apps, "call") as worker:
            for view in ("todos", "unread-activity", "unread-threads"):
                self.assertEqual(self.send("POST", "/slack/" + view)[0], 200)
                worker.assert_called_with({"op": "slackView", "app": bridge.SLACK, "view": view})
            worker.reset_mock()
            self.assertEqual(self.send("POST", "/slack/other")[0], 400)
            worker.assert_not_called()

    def test_state_reports_the_companion_version_from_its_info_plist(self):
        with open(Path(api.__file__).with_name("app") / "Info.plist", "rb") as file:
            version = plistlib.load(file)["CFBundleShortVersionString"]
        with patch.object(self.server.deck, "state", side_effect=lambda *args, **kwargs: {"windows": []}):
            self.assertEqual(self.send("GET", "/state")[1]["macVersion"], version)
        self.assertRegex(version, r"^0\.0\.[0-9]+$")

    def test_a_button_whose_target_is_gone_gets_410_so_the_phone_offers_to_pick_again(self):
        tab = "/tab/AAAAAAAA-0000-0000-0000-000000000001"
        with patch.object(self.server.deck, "tap", side_effect=MissingTarget("That iTerm tab has closed.")):
            self.assertEqual(self.send("POST", tab), (410, {"error": "That iTerm tab has closed.", "missing": True}))
        with patch.object(self.server.deck, "tap", side_effect=ValueError("Open iTerm and try again.")):
            self.assertEqual(self.send("POST", tab), (400, {"error": "Open iTerm and try again."}))

    def test_button_headers_are_bounded_and_lowercase_ids_unless_case_sensitive(self):
        chat, other = "abcdefab-0123-4567-89ab-cdef12345678", "12345678-0123-4567-89ab-cdef12345678"
        self.assertEqual(api.watch_ids([], targets.UUID), frozenset())
        self.assertIsNone(api.watch_ids(["all"], targets.UUID))
        self.assertEqual(api.watch_ids([chat.upper() + "," + other], targets.UUID), {chat, other})
        session = "ses_" + "Ab3" * 8 + "Cd"
        self.assertEqual(api.watch_ids([session], bridge.opencode.SESSION_ID, lower=False), {session})
        for headers in ([chat, other], ["../file"], [""], [",".join([chat] * 97)]):
            with self.assertRaises(ValueError):
                api.watch_ids(headers, targets.UUID)

    def test_codex_status_requires_authentication_and_explicit_page_interest(self):
        chat = "abcdefab-0123-4567-89ab-cdef12345678"
        headers = {"X-Bunny-Hop-Codex": chat.upper()}
        with patch.object(self.server.deck, "state", side_effect=lambda *args: {"windows": []}), \
             patch.object(self.server.deck.codex, "snapshot", return_value={chat: "busy"}) as snapshot:
            self.assertEqual(self.send("GET", "/state", "wrong", headers=headers)[0], 401)
            self.assertNotIn("codexActivity", self.send("GET", "/state")[1])
            self.assertEqual(self.send("GET", "/state", headers={"X-Bunny-Hop-Codex": "invalid"})[0], 400)
            snapshot.assert_not_called()
            self.assertEqual(self.send("GET", "/state", headers=headers)[1]["codexActivity"], {chat: "busy"})
            snapshot.assert_called_once_with({chat})

    def test_claude_code_sessions_list_open_and_report_status_for_requested_buttons(self):
        session = "abcdefab-0123-4567-89ab-cdef12345678"
        listed = [{"id": session, "name": "Fix login", "project": "atlas"}]
        with patch.object(self.server.deck, "state", side_effect=lambda *args: {"windows": []}), \
             patch.object(bridge.conversations, "recent_claude_code", return_value=listed), \
             patch.object(self.server.deck.claude, "by_session", return_value={"engine": "waiting"}), \
             patch.object(bridge.conversations, "claude_code_activity", return_value={session: "waiting"}) as activity, \
             patch.object(self.server.deck.mac_apps, "call") as worker:
            self.assertEqual(self.send("GET", "/chats/claude-code"), (200, {"items": listed}))
            self.assertNotIn("claudeCodeActivity", self.send("GET", "/state")[1])
            self.assertEqual(self.send("GET", "/state", headers={"X-Bunny-Hop-Claude-Code": "invalid"})[0], 400)
            activity.assert_not_called()
            state = self.send("GET", "/state", headers={"X-Bunny-Hop-Claude-Code": session.upper()})[1]
            self.assertEqual(state["claudeCodeActivity"], {session: "waiting"})
            activity.assert_called_once_with({session}, {"engine": "waiting"})
            self.assertEqual(self.send("GET", "/state", headers={"X-Bunny-Hop-Claude-Code": "all"})[0], 200)
            activity.assert_called_with(None, {"engine": "waiting"})
            self.assertEqual(self.send("POST", "/chat/claude-code/" + session)[0], 200)
            worker.assert_called_once_with({"op": "chat", "app": "com.anthropic.claudefordesktop",
                                            "url": "claude://code/continue?session=local_" + session})

    def test_opencode_sessions_list_open_and_report_status_for_requested_buttons(self):
        session = "ses_" + "Ab3" * 8 + "Cd"
        listed = [{"id": session, "name": "Fix login", "project": "atlas"}]
        with patch.object(self.server.deck, "state", side_effect=lambda *args: {"windows": []}), \
             patch.object(bridge.opencode, "recent", return_value=listed), \
             patch.object(self.server.deck.opencode, "by_session", return_value={session: "waiting"}) as activity, \
             patch.object(self.server.deck.mac_apps, "call") as worker:
            self.assertEqual(self.send("GET", "/chats/opencode"), (200, {"items": listed}))
            self.assertNotIn("openCodeActivity", self.send("GET", "/state")[1])
            for invalid in ("invalid", session.lower() + "x", session + ",../x"):
                self.assertEqual(self.send("GET", "/state", headers={"X-Bunny-Hop-OpenCode": invalid})[0], 400)
            activity.assert_not_called()
            state = self.send("GET", "/state", headers={"X-Bunny-Hop-OpenCode": session})[1]
            self.assertEqual(state["openCodeActivity"], {session: "waiting"})
            activity.assert_called_once_with({session})
            self.assertEqual(self.send("POST", "/chat/opencode/" + session)[0], 200)
            worker.assert_called_once_with({"op": "chat", "app": "ai.opencode.desktop",
                                            "url": "opencode://session/" + session})
            self.assertEqual(self.send("POST", "/chat/codex/" + session)[0], 400)

    @patch.object(commands, "run")
    def test_opencode_terminals_report_the_session_their_title_names(self, run):
        run.return_value = ("client\t/dev/a\t$1:@1\t11/1\t41-100\n"
                            "window\t$1:@1\tWork\t0\tapi\topencode\t41-100\t%1=/dev/p1\tOC | Fix login\n"
                            "window\t$1:@2\tWork\t1\tnew\topencode\t41-100\t%2=/dev/p2\tOpenCode\n"
                            "window\t$1:@3\tWork\t2\tsh\tfish\t41-100\t%3=/dev/p3\tOC | Fix login")
        deck = self.server.deck
        with patch.object(deck.claude, "snapshot", return_value={}), \
             patch.object(deck.programs, "snapshot", return_value={"/dev/p1": "opencode", "/dev/p2": "opencode"}), \
             patch.object(deck.opencode, "by_title", side_effect=lambda title: {"OC | Fix login": "busy"}.get(title)):
            windows = deck.state(None, "41-100/$1")["windows"]
        self.assertEqual([(w["name"], w.get("agentStatus"), w.get("agent")) for w in windows],
                         [("api", "busy", "opencode"), ("new", "idle", "opencode"), ("sh", "busy", "opencode")])
        tab = "ABCDEFAB-0123-4567-89AB-CDEF12345678"
        deck.iterm.tabs = {tab: {"tty": "/dev/ttys1", "name": "OC | Fix login (opencode)"}}
        deck.iterm.read_at = time.monotonic()
        with patch.object(deck.claude, "by_terminal", return_value={}), \
             patch.object(deck.programs, "snapshot", return_value={"/dev/ttys1": "opencode"}), \
             patch.object(deck.opencode, "by_title", return_value="waiting") as by_title:
            self.assertEqual(deck.tab_activity({tab.lower()}), {tab.lower(): {"status": "waiting", "agent": "opencode"}})
        by_title.assert_called_once_with("OC | Fix login (opencode)")

    def test_focused_claude_code_session_outlines_its_button(self):
        session = "ABCDEFAB-0123-4567-89AB-CDEF12345678"
        deck = self.server.deck
        for chat, route in ((["claude-code", session], "/chat/claude-code/" + session.lower()),
                            (["claude-code", "../etc"], None), (["unknown", session], None)):
            focus = {"routes": ["/apps/com.anthropic.claudefordesktop"], "chat": chat}
            with patch.object(deck.focus_observer, "call", return_value=focus):
                routes, _, _ = deck.foreground(["com.anthropic.claudefordesktop"])
            self.assertEqual(routes[0] if route else routes, route or ["/apps/com.anthropic.claudefordesktop"])

    def test_focused_opencode_session_outlines_its_button(self):
        session = "ses_" + "Op3nC0de" * 3 + "Ab"
        deck = self.server.deck
        for title, shown, route in (("Fix login · OpenCode", session, "/chat/opencode/" + session),
                                    ("Gone · OpenCode", None, None), ("OpenCode", None, None)):
            focus = {"routes": ["/apps/ai.opencode.desktop"], "openCodeTitle": title}
            with patch.object(deck.focus_observer, "call", return_value=focus), \
                 patch.object(deck.opencode, "shown_in_app", return_value=shown):
                routes, _, _ = deck.foreground(["ai.opencode.desktop"])
            self.assertEqual(routes, ([route] if route else []) + ["/apps/ai.opencode.desktop"])

    def test_action_rechecks_pairing_when_it_reaches_the_front_of_the_queue(self):
        with patch.object(companion.LANHandler, "authorized", side_effect=[True, False]), \
             patch.object(self.server.deck, "tap") as action:
            self.assertEqual(self.send("POST", "/slack/todos")[0], 401)
            action.assert_not_called()

    def test_tap_during_slow_refresh(self):
        reading, release = threading.Event(), threading.Event()

        def slow_state(*args):
            reading.set()
            release.wait(3)
            return {"windows": [], "notice": ""}

        with patch.object(self.server.deck, "state", slow_state), patch.object(self.server.deck.mac_apps, "call") as worker:
            thread = threading.Thread(target=self.send, args=("GET", "/state"))
            thread.start()
            try:
                self.assertTrue(reading.wait(2))
                self.assertEqual(self.send("POST", "/slack/todos")[0], 200)
                worker.assert_called_once_with({"op": "slackView", "app": bridge.SLACK, "view": "todos"})
            finally:
                release.set()
                thread.join()

    def test_multiple_clients_require_a_selection(self):
        with patch.object(commands, "run", return_value="client\t/dev/a\t$1:@1\t1/1\nclient\t/dev/b\t$2:@2\t2/2"):
            self.assertTrue(self.server.deck.state()["needsTmuxClient"])

    @patch.object(commands, "run")
    def test_tab_picker_matches_session_names_by_tty_and_keeps_iterm_titles(self, run):
        names = ["R&D 🐇 #1; café", "資料\u2028Q \\ #{literal} | \"two\""]
        rows = [
            {"id": "a", "tty": "/dev/a", "name": "ssh", "location": "Window 1 · Tab 1"},
            {"id": "b", "tty": "/dev/b", "name": "ssh", "location": "Window 2 · Tab 2"},
            {"id": "c", "tty": "/dev/c", "name": "notes", "location": "Window 3 · Tab 1"},
        ]
        run.return_value = f"/dev/b\t$2:@2\t2/2\t41-100\t{names[1]}\n/dev/a\t$1:@1\t1/1\t41-100\t{names[0]}"
        with patch.object(self.server.deck.iterm.reader, "call", return_value={"tabs": rows}) as reader:
            status, response = self.send("GET", "/tabs")
        reader.assert_called_once_with({"op": "tabs"}, timeout=10)
        self.assertEqual(status, 200)
        expected = [{"id": row["id"], "name": row["name"], "location": row["location"], "tmux": i < 2}
                    for i, row in enumerate(rows)]
        for i, name in enumerate(names):
            expected[i].update(sessionName=name, sessionKey=f"41-100/${i + 1}")
        self.assertEqual(response["tabs"], expected)
        run.assert_called_once_with("tmux", "list-clients", "-F", tmux.CLIENT_FORMAT + "\t#{client_session}")

    def test_only_authenticated_rename_accepts_a_bounded_json_name(self):
        route = "/tmux/41-100/$1:@2/rename"
        data = json.dumps({"name": "資料 · bunny 🐇"}).encode()
        headers = {"Content-Type": "application/json", "X-Bunny-Hop-Session": "41-100/$1"}
        with patch.object(self.server.deck.restarts, "windows", return_value=[]), \
             patch.object(self.server.deck, "rename_window", return_value="資料 · bunny 🐇") as rename:
            self.assertEqual(self.send("POST", route, body=data, headers=headers), (200, {"name": "資料 · bunny 🐇"}))
            rename.assert_called_once_with("$1:@2", "資料 · bunny 🐇", None, "41-100", "41-100/$1")
            rename.reset_mock()
            self.assertEqual(self.send("POST", route, "wrong", body=data, headers=headers)[0], 401)
            for path, body in [(route, b"{}"), (route, b"[]"), (route, b"x" * 2049), ("/window/$1:@2/rename", data)]:
                self.assertEqual(self.send("POST", path, body=body, headers=headers)[0], 400)
            rename.assert_not_called()

    def test_rename_checks_the_name_and_session_before_changing_a_window(self):
        deck = self.server.deck
        with patch.object(commands, "run") as run:
            for name in (None, "", " ", "line\nbreak", "a" * 129):
                with self.assertRaises(ValueError):
                    deck.rename_window("$1:@2", name, None, "41-100", "41-100/$1")
            with self.assertRaisesRegex(ValueError, "requested tmux session"):
                deck.rename_window("$2:@2", "Other session", None, "41-100", "41-100/$1")
            run.assert_not_called()

    @patch.object(commands, "run")
    def test_a_page_shows_only_its_own_sessions_windows(self, run):
        deck = self.server.deck
        deck.iterm.tabs = {"chosen": {"tty": "/dev/test", "client": "42/7"}}
        run.return_value = ("client\t/dev/test\t$1:@1\t42/7\t41-100\n"
                            "window\t$1:@1\ts1\t0\tOne\tshell\t41-100\t%1=/dev/tty1\n"
                            "window\t$2:@2\ts2\t0\tTwo\tshell\t41-100\t%3=/dev/tty3")
        with patch.object(deck.claude, "snapshot", return_value={("41-100", "%1"): "idle",
                                                                 ("41-100", "%2"): "waiting"}) as snapshot:
            windows = deck.state("chosen")["windows"]
        self.assertEqual([(w["name"], w["active"]) for w in windows], [("One", True)])
        self.assertEqual((windows[0]["agentStatus"], windows[0]["agent"]), ("idle", "claude"))
        snapshot.assert_called_once_with({"/dev/tty1": ("41-100", "%1")})

    @patch.object(commands, "run")
    def test_codex_windows_report_the_state_in_their_title(self, run):
        run.return_value = ("client\t/dev/a\t$1:@1\t11/1\t41-100\n"
                            "window\t$1:@1\tWork\t0\tapi\tcodex\t41-100\t%1=/dev/p1\t\u280b Fix login | api\n"
                            "window\t$1:@2\tWork\t1\tweb\tcodex\t41-100\t%2=/dev/p2\t[ ! ] Action Required | Plan | web\n"
                            "window\t$1:@3\tWork\t2\tdocs\tcodex\t41-100\t%3=/dev/p3\tdocs\n"
                            "window\t$1:@4\tWork\t3\tshell\tfish\t41-100\t%4=/dev/p4\t\u280b busy | shell\n"
                            "window\t$1:@5\tWork\t4\tclaude\tcodex\t41-100\t%5=/dev/p5\t\u280b both | x")
        deck = self.server.deck
        with patch.object(deck.claude, "snapshot", return_value={("41-100", "%5"): "waiting"}), \
             patch.object(deck.programs, "snapshot", return_value={"/dev/p4": "python3", "/dev/p5": "x"}) as programs:
            status = deck.state(None, "41-100/$1")
        agents = [(w["name"], w.get("agentStatus"), w.get("agent")) for w in status["windows"]]
        self.assertEqual(agents, [("api", "busy", "codex"), ("web", "waiting", "codex"), ("docs", "idle", "codex"),
                                  ("shell", "busy", "program"), ("claude", "waiting", "claude")])
        self.assertEqual(sorted(programs.call_args.args[0]), ["/dev/p1", "/dev/p2", "/dev/p3", "/dev/p4", "/dev/p5"])
        self.assertEqual(status["pinWindows"][1], {"pinRoute": "/tmux/41-100/$1:@2", "name": "web",
                                                   "agentStatus": "waiting", "agent": "codex"})
        self.assertEqual(status["pinWindows"][3], {"pinRoute": "/tmux/41-100/$1:@4", "name": "shell",
                                                   "agentStatus": "busy", "agent": "program", "program": "python3"})

    def test_iterm_tabs_report_an_agent_or_a_running_program_for_requested_buttons(self):
        deck = self.server.deck
        claude_tab, program_tab, idle_tab, new_tab, codex_tab, quiet_codex_tab, reported_claude_tab = (
            f"{n}BCDEFAB-0123-4567-89AB-CDEF12345678" for n in "ABCDEF0")
        deck.iterm.tabs = {claude_tab: {"id": claude_tab, "tty": "/dev/ttys1"}, program_tab: {"id": program_tab, "tty": "/dev/ttys2"},
                     idle_tab: {"id": idle_tab, "tty": "/dev/ttys3"}, codex_tab: {"id": codex_tab, "tty": "/dev/ttys5"},
                     quiet_codex_tab: {"id": quiet_codex_tab, "tty": "/dev/ttys6"},
                     reported_claude_tab: {"id": reported_claude_tab, "tty": "/dev/ttys7"}}
        deck.iterm.read_at = time.monotonic()
        def only(found):
            def read(keys):
                keys = set(keys)
                return {key: value for key, value in found.items() if key in keys}
            return read
        # iTerm reports Codex and Claude Code status. A stale status for a tab whose agent quit is ignored.
        iterm = {codex_tab: "busy", reported_claude_tab: "waiting", program_tab: "idle"}
        programs_found = {"/dev/ttys1": "claude", "/dev/ttys2": "python3", "/dev/ttys5": "codex", "/dev/ttys6": "codex",
                          "/dev/ttys7": "claude"}
        with patch.object(deck, "state", side_effect=lambda *args: {"windows": []}), \
             patch.object(deck.claude, "by_terminal", side_effect=only({"/dev/ttys1": "waiting", "/dev/ttys7": "busy"})) as claude, \
             patch.object(deck.programs, "snapshot", side_effect=only(programs_found)) as programs, \
             patch.object(deck.iterm.session_status, "snapshot", side_effect=only(iterm)) as reported, \
             patch.object(iterm_tabs, "Thread") as reader:
            self.assertNotIn("tabActivity", self.send("GET", "/state")[1])
            self.assertEqual(self.send("GET", "/state", headers={"X-Bunny-Hop-Tabs": "invalid"})[0], 400)
            reader.assert_not_called()
            ids = ",".join((claude_tab, program_tab, idle_tab, codex_tab, quiet_codex_tab, reported_claude_tab))
            state = self.send("GET", "/state", headers={"X-Bunny-Hop-Tabs": ids})[1]
            self.assertEqual(state["tabActivity"], {
                claude_tab.lower(): {"status": "waiting", "agent": "claude"},
                program_tab.lower(): {"status": "busy", "agent": "program", "program": "python3"},
                codex_tab.lower(): {"status": "busy", "agent": "codex"},
                reported_claude_tab.lower(): {"status": "waiting", "agent": "claude"}})
            self.assertEqual(claude.call_args.args[0].keys(), {f"/dev/ttys{n}" for n in (1, 2, 3, 5, 6, 7)})
            self.assertEqual(set(reported.call_args.args[0]), {claude_tab, codex_tab, quiet_codex_tab, reported_claude_tab})
            self.assertEqual(programs.call_count, 1)
            reader.assert_not_called()
            # An unknown tab triggers at most one iTerm read every 15 seconds.
            self.send("GET", "/state", headers={"X-Bunny-Hop-Tabs": new_tab})
            reader.assert_not_called()
            deck.iterm.read_at -= 16
            self.send("GET", "/state", headers={"X-Bunny-Hop-Tabs": new_tab})
            self.send("GET", "/state", headers={"X-Bunny-Hop-Tabs": new_tab})
            reader.assert_called_once_with(target=deck.iterm.read_quietly, daemon=True)

    @patch.object(commands, "run")
    def test_pinned_tmux_window_rejects_recycled_ids_after_restart(self, run):
        run.return_value = "42-101\n/dev/test\t$1:@1\t57/9"
        with self.assertRaisesRegex(ValueError, "tmux restarted"):
            self.server.deck.open_target(targets.TmuxWindow("41-100", "$1:@1"), None, "41-100/$1")
        self.assertEqual(run.call_count, 1)

    @patch.object(commands, "run")
    def test_scoped_pages_share_one_attached_pin_snapshot(self, run):
        run.return_value = ("client\t/dev/a\t$1:@1\t11/1\t41-100\nclient\t/dev/b\t$2:@2\t22/2\t41-100\n"
                            "window\t$1:@1\tWork\t0\tSame\tsh\t41-100\t%1=/dev/p1\n"
                            "window\t$2:@2\tHome\t0\tSame\tsh\t41-100\t%2=/dev/p2\n"
                            "window\t$3:@3\tDetached\t0\tOther\tsh\t41-100\t%3=/dev/p3")
        deck = self.server.deck
        deck.iterm.tabs = {"old": {"tty": "/dev/b", "client": "22/2"}}
        with patch.object(deck.claude, "snapshot", return_value={("41-100","%2"): "busy"}) as snapshot:
            for key, target in [("41-100/$1", "$1:@1"), ("41-100/$2", "$2:@2"), ("auto", None), ("99-999/$1", None)]:
                status = deck.state("old" if key != "auto" else None, key)
                self.assertEqual([w["target"] for w in status["windows"]], [target] if target else [])
                self.assertEqual(status.get("sessionKey"), key if target else None)
                self.assertEqual(bool(status.get("needsTmuxClient")), target is None)
                self.assertEqual(status["pinWindows"], [{"pinRoute": "/tmux/41-100/$1:@1", "name": "Same"},
                                 {"pinRoute": "/tmux/41-100/$2:@2", "name": "Same", "agentStatus": "busy",
                                  "agent": "claude"}])
            self.assertEqual((run.call_count, snapshot.call_count), (4, 4))

    def test_ambiguous_clients_require_a_matching_tab_and_actions_reject_another_session(self):
        deck = self.server.deck
        clients = {t: tmux.TmuxClient("$1:@1", t + "/1", "41-100") for t in ("a", "b")}
        deck.iterm.tabs = {"second": {"tty": "b", "client": "b/1"}}
        self.assertEqual(deck.session_client(clients, "41-100/$1", "second"), "b")
        for source in (None, "closed"):
            with self.assertRaises(tmux.ChooseTmuxClient):
                deck.session_client(clients, "41-100/$1", source)
        with patch.object(commands, "run") as run:
            for key in ["41-100/$2","42-100/$1","auto"]:
                with self.assertRaisesRegex(ValueError,"requested tmux session"):
                    deck.open_target(targets.TmuxWindow("41-100", "$1:@1"), session=key)
            self.assertEqual(self.send("GET","/state",headers={"X-Bunny-Hop-Session":"not a key"})[0],400)
            run.assert_not_called()

    @patch.object(commands, "run")
    def test_single_iterm_client_finds_host_tab_without_setup(self, run):
        deck = bridge.Deck("iTerm")
        deck.iterm.tabs = {"asession": {"id": "asession", "tty": "/dev/test", "client": "42/7"}}
        run.side_effect = ["41-100\n$1:@2\n/dev/test\t$1:@1\t42/7\t41-100", "ok:Two"]
        with patch.object(deck.iterm, "select", return_value="/dev/test") as focus:
            deck.open_target(targets.TmuxWindow("41-100", "$1:@2"), None, "41-100/$1")
        focus.assert_called_once_with("asession")
        self.assertEqual(run.call_args.args[:3], ("tmux", "if-shell", "-F"))
