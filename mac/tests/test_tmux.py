"""Integration with an attached client on a private tmux socket."""
import os
import pty
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from mac import bunny_hop as bridge
from mac import commands, targets, tmux
from mac.iterm_focus import MissingTarget


class TmuxIntegrationTest(unittest.TestCase):
    def test_select_rename_and_close_window(self):
        with tempfile.TemporaryDirectory() as folder:
            socket = str(Path(folder) / "tmux.sock")
            cmd = ["tmux", "-S", socket, "-f", "/dev/null"]
            env = dict(os.environ, TERM="xterm-256color")
            env.pop("TMUX", None)

            def run_tmux(*args):
                return subprocess.check_output(cmd + list(args), env=env, text=True, timeout=5).strip()

            first = run_tmux("new-session", "-dP", "-F", "#{session_id}:#{window_id}",
                         "-s", "test", "-n", "First", "sleep 60")
            master, slave = pty.openpty()
            client = None
            try:
                second = run_tmux("new-window", "-dP", "-F", "#{session_id}:#{window_id}",
                              "-t", "test:", "-n", "Second", "sleep 60")
                client = subprocess.Popen(cmd + ["attach", "-t", "test"], env=env,
                                          stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
                for _ in range(50):
                    if run_tmux("list-clients"):
                        break
                    time.sleep(.05)
                self.assertIsNone(client.poll())

                original_run = commands.run

                def isolated_run(binary, *args):
                    self.assertEqual(binary, "tmux")
                    return original_run("tmux", "-S", socket, *args)

                deck = bridge.Deck("Terminal")
                with patch.object(commands, "run", isolated_run), patch.object(deck.mac_apps, "call"), \
                        patch.object(deck.claude, "snapshot", return_value={}):
                    opened = deck.state()
                    self.assertEqual([w["target"] for w in opened["windows"]], [first, second])
                    key = opened["sessionKey"]
                    server = key.partition("/")[0]
                    run_tmux("set-option", "-w", "-t", second, "automatic-rename", "on")
                    name = r"-bunny #{session_name} 🐇\test;"
                    self.assertEqual(deck.rename_window(second, name, None, server, key), name)
                    self.assertEqual(run_tmux("show-options", "-wv", "-t", second, "automatic-rename"), "off")
                    state = deck.state()["windows"]
                    self.assertEqual([(w["name"], w["active"]) for w in state],
                                     [("First", True), (name, False)])
                    self.assertEqual(run_tmux("display", "-p", "-t", second, "#{session_name}"), "test")
                    deck.tap(state[1]["pinRoute"], None, key)
                    deck.rename_window(second, "Renamed", None, server, key)
                    self.assertEqual([w["name"] for w in deck.state()["windows"] if w["active"]], ["Renamed"])
                    run_tmux("kill-window", "-t", second)
                    with patch.object(deck.iterm, "select") as focus:
                        with self.assertRaisesRegex(ValueError, "window has closed"):
                            deck.open_target(targets.parse(state[1]["pinRoute"]), "closed-window-tab", key)
                        focus.assert_not_called()
                    with self.assertRaises(ValueError):
                        deck.rename_window(second, "Already closed", None, server, key)
                    self.assertEqual([w["target"] for w in deck.state()["windows"] if w["active"]], [first])
                    tty = os.ttyname(slave)
                    original = tmux.clients(include_session_name=True)[tty]
                    self.assertEqual(original.session_name, "test")
                    session = "R&D #1; 資料 🐇"
                    run_tmux("rename-session", "-t", first.partition(":")[0], session)
                    renamed = tmux.clients(include_session_name=True)[tty]
                    self.assertEqual((renamed.session_name, renamed.identity), (session, original.identity))
                    scoped = deck.state(session="auto")
                    key = scoped["sessionKey"]
                    self.assertEqual(key, renamed.session_key)
                    route = scoped["windows"][0]["pinRoute"]
                    deck.tap(route, None, key)
                    new_name = """QA 'home' "$PATH" #{session_name} 🐇;"""
                    self.assertEqual(deck.rename_window(first, new_name, None, server, key), new_name)
                    for server, ident in [("0-0/" + renamed.session_id, renamed.identity), (key, "0/0")]:
                        with self.assertRaisesRegex(ValueError, "changed"):
                            tmux.change_session_window(first, server, ident, "wrong window")
                    self.assertEqual(deck.state(session=key)["pinWindows"][0]["name"], new_name)
            finally:
                run_tmux("kill-server")
                os.close(master)
                os.close(slave)
                if client:
                    client.wait(timeout=5)

    def test_buttons_follow_same_named_windows_after_the_tmux_server_restarts(self):
        with tempfile.TemporaryDirectory() as folder:
            socket = str(Path(folder) / "tmux.sock")
            cmd = ["tmux", "-S", socket, "-f", "/dev/null"]
            env = dict(os.environ, TERM="xterm-256color")
            env.pop("TMUX", None)

            def run_tmux(*args):
                return subprocess.check_output(cmd + list(args), env=env, text=True, timeout=5).strip()

            def start(*windows):
                """Start a server with session "work" and the named windows, and attach a client to it."""
                master, slave = pty.openpty()
                run_tmux("new-session", "-d", "-s", "work", "-n", windows[0], "sleep 60")
                for name in windows[1:]:
                    run_tmux("new-window", "-d", "-t", "work:", "-n", name, "sleep 60")
                client = subprocess.Popen(cmd + ["attach", "-t", "work"], env=env,
                                          stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
                for _ in range(50):
                    if run_tmux("list-clients"):
                        break
                    time.sleep(.05)
                return master, slave, client

            original_run = commands.run

            def isolated_run(binary, *args):
                return original_run("tmux", "-S", socket, *args) if binary == "tmux" else original_run(binary, *args)

            deck = bridge.Deck("Terminal")
            opened = []
            try:
                with patch.object(commands, "run", isolated_run), patch.object(deck.mac_apps, "call"), \
                        patch.object(deck.claude, "snapshot", return_value={}):
                    opened.append(start("editor", "logs"))
                    before = deck.state(session="auto")
                    key = before["sessionKey"]
                    route = next(pin["pinRoute"] for pin in before["pinWindows"] if pin["name"] == "logs")
                    run_tmux("kill-server")
                    opened[-1][2].wait(timeout=5)
                    # The windows come back in another order, so tmux gives them other IDs.
                    opened.append(start("logs", "editor"))
                    after = deck.state(session=key)
                    self.assertNotEqual(after["sessionKey"], key)
                    # The page's old session key still shows that session's windows, now under the new key.
                    self.assertEqual(sorted(window["name"] for window in after["windows"]), ["editor", "logs"])
                    pins = {pin["pinRoute"]: pin["name"] for pin in after["pinWindows"]}
                    self.assertEqual(pins[route], "logs")
                    target, _ = deck.restarts.follow(targets.parse(route), key)
                    self.assertNotEqual(target.route, route)
                    deck.tap(route, None, key)
                    self.assertEqual(run_tmux("display", "-p", "#{window_name}"), "logs")
                    run_tmux("rename-window", "-t", "work:logs", "renamed")
                    with self.assertRaisesRegex(MissingTarget, "No tmux window called “logs” is open in the session “work”"):
                        deck.tap(route, None, key)
            finally:
                subprocess.run(cmd + ["kill-server"], env=env, capture_output=True, timeout=5)
                for master, slave, client in opened:
                    os.close(master)
                    os.close(slave)
                    client.wait(timeout=5)
