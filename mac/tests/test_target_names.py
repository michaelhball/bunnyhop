import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from mac import bunny_hop as bridge
from mac import commands, targets, tmux
from mac import target_names
from mac.iterm_focus import MissingTarget
from mac.target_names import TargetNames


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


class TargetNamesTest(unittest.TestCase):
    def test_names_persist_refresh_rarely_and_expire_unused(self):
        with tempfile.TemporaryDirectory() as folder:
            path, clock = Path(folder, "names.json"), Clock()
            names = TargetNames(path, clock)
            names.remember({"/tmux/1-1/$1:@1": ("work", "editor", "0")}, server="1-1")
            # A background thread saves changes. Requests never write the file themselves.
            self.assertFalse(path.exists())
            names.save()
            self.assertEqual(TargetNames(path, clock).name("/tmux/1-1/$1:@1"), ("work", "editor", "0"))
            clock.now += 1
            names.remember({"/tmux/1-1/$1:@2": ("work", "logs", "1")})
            # Saving waits a few seconds, so a burst of polls writes the file once.
            self.assertIsNone(TargetNames(path, clock).name("/tmux/1-1/$1:@2"))
            clock.now += target_names.SAVE_EVERY
            names.save()
            self.assertEqual(TargetNames(path, clock).name("/tmux/1-1/$1:@2"), ("work", "logs", "1"))
            clock.now += target_names.KEEP_FOR - 10
            self.assertEqual(names.name("/tmux/1-1/$1:@1"), ("work", "editor", "0"))
            clock.now += 20
            names.close()
            saved = json.loads(path.read_text())["names"]
            self.assertEqual(sorted(saved), ["/tmux/1-1/$1:@1"])

    def test_earlier_servers_are_the_most_recent_others(self):
        clock = Clock()
        names = TargetNames(None, clock)
        for server in ("1-1", "2-2", "3-3", "4-4", "5-5"):
            clock.now += target_names.REFRESH_AFTER + 1
            names.remember({}, server=server)
        self.assertEqual(names.earlier_servers("5-5"), ["4-4", "3-3", "2-2"])

    def test_names_saved_under_kind_and_id_load_under_the_routes_buttons_use(self):
        tab = "aaaaaaaa-0000-0000-0000-000000000001"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "names.json")
            path.write_text(json.dumps({"names": {"window:1-1/$1:@1": ["work", "editor", "0", 1],
                                                  "session:1-1/$1": ["work", 1],
                                                  "tab:" + tab: ["title", "Review", 1],
                                                  "app:com.brave.Browser/tab_42_1.0_7": ["tab", "0a0b", "2", 1]}}))
            names = TargetNames(path, Clock())
        self.assertEqual(names.name("/tmux/1-1/$1:@1"), ("work", "editor", "0"))
        self.assertEqual(names.name("session:1-1/$1"), ("work",))
        self.assertEqual(names.name("/tab/" + tab.upper()), ("title", "Review"))
        self.assertEqual(names.name("/apps/com.brave.Browser/tab_42_1.0_7"), ("tab", "0a0b", "2"))

    def test_a_damaged_file_starts_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "names.json")
            path.write_text("{not json")
            self.assertIsNone(TargetNames(path).name("/tab/A"))


class FollowRestartTest(unittest.TestCase):
    def setUp(self):
        self.deck = bridge.Deck("iTerm")

    def windows(self, server, *rows):
        return [tmux.Window(server, f"$1:@{i}", str(index), session, name)
                for i, (index, session, name) in enumerate(rows, start=1)]

    def test_tmux_buttons_and_pages_follow_same_named_windows_after_a_restart(self):
        before = self.deck.restarts.remember(self.windows("10-100", (0, "work", "editor"), (1, "work", "logs"),
                                                         (2, "work", "logs")))
        after = self.deck.restarts.remember([tmux.Window("20-200", "$4:@9", "2", "work", "logs"),
                                            tmux.Window("20-200", "$4:@8", "1", "work", "logs"),
                                            tmux.Window("20-200", "$4:@7", "0", "work", "editor")])
        self.assertEqual(self.deck.restarts.live_route(before[0].route, after), "/tmux/20-200/$4:@7")
        # Two windows share a name, so each button keeps its own position.
        self.assertEqual(self.deck.restarts.live_route(before[1].route, after), "/tmux/20-200/$4:@8")
        self.assertEqual(self.deck.restarts.live_route(before[2].route, after), "/tmux/20-200/$4:@9")
        self.assertIsNone(self.deck.restarts.live_route("/tmux/10-100/$1:@99", after))
        self.assertEqual(self.deck.restarts.live_session("10-100/$1", after), "20-200/$4")
        self.assertEqual(self.deck.restarts.live_session("10-100/$7", after), "10-100/$7")
        self.assertEqual(self.deck.restarts.former_routes(after), {before[0].route: "/tmux/20-200/$4:@7",
                                                          before[1].route: "/tmux/20-200/$4:@8",
                                                          before[2].route: "/tmux/20-200/$4:@9"})
        renamed = [after[0], after[1], tmux.Window("20-200", "$4:@7", "0", "work", "notes")]
        self.assertIsNone(self.deck.restarts.live_route(before[0].route, renamed))
        self.assertEqual(self.deck.restarts.follow(targets.parse(before[1].route), after),
                         targets.TmuxWindow("20-200", "$4:@8"))
        with self.assertRaisesRegex(MissingTarget, "No tmux window called “editor” is open in the session “work”"):
            self.deck.restarts.follow(targets.parse(before[0].route), renamed)
        with self.assertRaisesRegex(MissingTarget, "tmux restarted"):
            self.deck.restarts.follow(targets.TmuxWindow("10-100", "$1:@99"), after)
        with self.assertRaisesRegex(MissingTarget, "This tmux window has closed"):
            self.deck.restarts.follow(targets.TmuxWindow("20-200", "$4:@99"), after)
        focused = self.deck.with_former_routes(["/tmux/20-200/$4:@7", "/apps/com.googlecode.iterm2"],
                                               self.deck.restarts.former_routes(after))
        self.assertEqual(focused, ["/tmux/20-200/$4:@7", before[0].route, "/apps/com.googlecode.iterm2"])

    def test_a_live_page_learns_its_session_and_tab_after_a_restart(self):
        old_tab, new_tab = "AAAAAAAA-0000-0000-0000-000000000001", "BBBBBBBB-0000-0000-0000-000000000001"
        self.deck.restarts.remember([tmux.Window("10-100", "$1:@1", "0", "work", "editor")])
        self.deck.names.remember({"/tab/" + old_tab.upper(): ("tmux", "work")})
        self.deck.iterm.tabs = {new_tab: {"id": new_tab, "tty": "/dev/ttys011", "tabName": ("tmux", "work")}}
        self.deck.iterm.read_at = time.monotonic()
        rows = ("client\t/dev/ttys011\t$4:@7\t1/1\t20-200\n"
                "window\t$4:@7\twork\t0\teditor\tzsh\t20-200\t%1=/dev/ttys011\t")
        with patch.object(commands, "run", return_value=rows), patch.object(self.deck.claude, "snapshot", return_value={}):
            state = self.deck.state(source=old_tab, session="10-100/$1")
        self.assertEqual((state["sessionKey"], state["sourceTab"]), ("20-200/$4", new_tab))
        self.assertEqual([window["name"] for window in state["windows"]], ["editor"])

    def test_tab_buttons_follow_the_tab_with_the_same_tmux_session_or_title(self):
        old_tabs = [{"id": "AAAAAAAA-0000-0000-0000-000000000001", "tty": "/dev/ttys001", "name": "zsh", "title": "",
                     "location": "Window 1 · Tab 1"},
                    {"id": "AAAAAAAA-0000-0000-0000-000000000002", "tty": "/dev/ttys002", "name": "claude",
                     "title": "Review", "location": "Window 1 · Tab 2"},
                    {"id": "AAAAAAAA-0000-0000-0000-000000000003", "tty": "/dev/ttys003", "name": "zsh", "title": "",
                     "location": "Window 1 · Tab 3"}]
        new_tabs = [{**old_tabs[1], "id": "BBBBBBBB-0000-0000-0000-000000000002", "tty": "/dev/ttys012"},
                    {**old_tabs[0], "id": "BBBBBBBB-0000-0000-0000-000000000001", "tty": "/dev/ttys011"}]
        work = "/dev/ttys001\t$1:@1\t1/1\t10-100\twork"
        with patch.object(self.deck.iterm.reader, "call", return_value={"tabs": old_tabs}), \
             patch.object(commands, "run", return_value=work):
            self.deck.iterm.discover()
        with patch.object(self.deck.iterm.reader, "call", return_value={"tabs": new_tabs}), \
             patch.object(commands, "run", return_value=work.replace("ttys001", "ttys011")):
            self.deck.iterm.discover()
        old, new = old_tabs[0]["id"], new_tabs[1]["id"]
        self.assertEqual(self.deck.iterm.current(old), new)
        self.assertEqual(self.deck.iterm.current(old.lower()), new)
        self.assertEqual(self.deck.iterm.current(old_tabs[1]["id"]), new_tabs[0]["id"])
        # A tab with neither a tmux session nor its own title keeps its old ID, so the usual notice explains.
        self.assertEqual(self.deck.iterm.current(old_tabs[2]["id"], discover=False), old_tabs[2]["id"])
        self.assertEqual(self.deck.iterm.former_routes(), {"/tab/" + old: "/tab/" + new,
                                                           "/tab/" + old_tabs[1]["id"]: "/tab/" + new_tabs[0]["id"]})
        self.assertEqual(self.deck.with_former_routes(["/tab/" + new], {}), ["/tab/" + new, "/tab/" + old])
        with patch.object(self.deck.programs, "snapshot", return_value={"/dev/ttys011": "python3"}), \
             patch.object(self.deck.claude, "by_terminal", return_value={}), \
             patch.object(self.deck.iterm.session_status, "snapshot", return_value={}):
            activity = self.deck.tab_activity([old.lower(), new.lower()])
        busy = {"status": "busy", "agent": "program", "program": "python3"}
        self.assertEqual(activity, {old.lower(): busy, new.lower(): busy})
        # With two live tabs titled Review, a tap on the old Review button cannot choose, so neither tab outlines it.
        twins = [new_tabs[0], {**new_tabs[0], "id": "BBBBBBBB-0000-0000-0000-000000000003", "tty": "/dev/ttys013"}]
        with patch.object(self.deck.iterm.reader, "call", return_value={"tabs": twins}), \
             patch.object(commands, "run", return_value=""):
            self.deck.iterm.discover()
        self.assertEqual(self.deck.iterm.current(old_tabs[1]["id"], discover=False), old_tabs[1]["id"])
        self.assertNotIn("/tab/" + old_tabs[1]["id"], self.deck.iterm.former_routes())

    def test_browser_buttons_keep_addresses_and_window_names_from_the_picker(self):
        brave = "com.brave.Browser"
        tab, window = "tab_42_123.000_7", "browser_42_123.000_3"
        listed = {"items": [{"id": tab, "name": "Docs", "location": "Window 1 · Tab 2", "address": "0a0b0c0d",
                             "position": 2}]}
        windows = {"items": [{"id": window, "name": "Docs", "given": "Research", "addresses": ["0a0b0c0d", "1"]}]}
        with patch.object(self.deck.mac_apps, "call", side_effect=[listed, windows, {}, {}]) as call:
            self.assertEqual(self.deck.list_apps(f"/apps/{brave}/tabs")["items"],
                             [{"id": tab, "name": "Docs", "location": "Window 1 · Tab 2"}])
            self.assertEqual(self.deck.list_apps(f"/apps/{brave}")["items"],
                             [{"id": window, "name": "Docs"}])
            self.deck.tap(f"/apps/{brave}/{tab}")
            self.deck.tap(f"/apps/{brave}/{window}")
        self.assertEqual(call.call_args_list[2].args[0]["remembered"],
                         {"kind": "tab", "address": "0a0b0c0d", "position": 2})
        self.assertEqual(call.call_args_list[3].args[0]["remembered"],
                         {"kind": "window", "given": "Research", "addresses": ["0a0b0c0d", "1"]})
        # After the browser restarts, the front tab and window outline the buttons pinned before.
        front = [f"/apps/{brave}/tab_77_456.000_9", f"/apps/{brave}/browser_77_456.000_1", f"/apps/{brave}"]
        aliases = self.deck.former_browser_routes(front, {"frontAddress": "0a0b0c0d", "frontGiven": "Research"})
        self.assertEqual(aliases, {f"/apps/{brave}/{tab}": front[0], f"/apps/{brave}/{window}": front[1]})
        self.assertEqual(self.deck.with_former_routes(front, aliases),
                         [front[0], f"/apps/{brave}/{tab}", front[1], f"/apps/{brave}/{window}", front[2]])
        # A pinned tab that navigates keeps its new address, and buttons in the same browser run are left alone.
        self.assertEqual(self.deck.former_browser_routes([f"/apps/{brave}/{tab}"], {"frontAddress": "99999999"}), {})
        self.assertEqual(self.deck.remembered_browser(f"/apps/{brave}/{tab}")["address"], "99999999")
        # Another app's window is found by its title after the app or the bridge restarts.
        with patch.object(self.deck.mac_apps, "call", return_value={"items": [{"id": "ax_1", "name": "Drafts"}]}):
            self.assertEqual(self.deck.list_apps("/apps/org.example.notes")["items"],
                             [{"id": "ax_1", "name": "Drafts"}])
        self.assertEqual(self.deck.remembered_browser("/apps/org.example.notes/ax_1"), {"kind": "titled", "title": "Drafts"})


if __name__ == "__main__":
    unittest.main()
