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


class TmuxIntegrationTest(unittest.TestCase):
    def test_select_rename_and_close_window(self):
        with tempfile.TemporaryDirectory() as folder:
            socket = str(Path(folder) / "tmux.sock")
            cmd = ["tmux", "-S", socket, "-f", "/dev/null"]
            env = dict(os.environ, TERM="xterm-256color")
            env.pop("TMUX", None)

            def tmux(*args):
                return subprocess.check_output(cmd + list(args), env=env, text=True, timeout=5).strip()

            first = tmux("new-session", "-dP", "-F", "#{session_id}:#{window_id}",
                         "-s", "test", "-n", "First", "sleep 60")
            master, slave = pty.openpty()
            client = None
            try:
                second = tmux("new-window", "-dP", "-F", "#{session_id}:#{window_id}",
                              "-t", "test:", "-n", "Second", "sleep 60")
                client = subprocess.Popen(cmd + ["attach", "-t", "test"], env=env,
                                          stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
                for _ in range(50):
                    if tmux("list-clients"):
                        break
                    time.sleep(.05)
                self.assertIsNone(client.poll())

                original_run = bridge.run

                def isolated_run(binary, *args):
                    self.assertEqual(binary, "tmux")
                    return original_run("tmux", "-S", socket, *args)

                deck = bridge.Deck(None, "Terminal", None)
                with patch.object(bridge, "run", isolated_run), patch.object(deck, "activate"), \
                        patch.object(deck.claude, "snapshot", return_value={}):
                    self.assertEqual([w["target"] for w in deck.state()["windows"]], [first, second])
                    tmux("set-option", "-w", "-t", second, "automatic-rename", "on")
                    name = r"-bunny #{session_name} 🐇\test;"
                    self.assertEqual(deck.rename_window(second, name), name)
                    self.assertEqual(tmux("show-options", "-wv", "-t", second, "automatic-rename"), "off")
                    state = deck.state()["windows"]
                    self.assertEqual([(w["name"], w["active"]) for w in state],
                                     [("First", True), (name, False)])
                    self.assertEqual(tmux("display", "-p", "-t", second, "#{session_name}"), "test")
                    deck.action(state[1]["pinRoute"])
                    deck.rename_window(second, "Renamed")
                    self.assertEqual([w["name"] for w in deck.state()["windows"] if w["active"]], ["Renamed"])
                    tmux("kill-window", "-t", second)
                    with patch.object(deck, "focus_tab") as focus:
                        with self.assertRaisesRegex(ValueError, "window is no longer available"):
                            deck.action("/window/" + second, source="closed-window-tab")
                        focus.assert_not_called()
                    with self.assertRaises(ValueError):
                        deck.rename_window(second, "Already closed")
                    self.assertEqual([w["target"] for w in deck.state()["windows"] if w["active"]], [first])
                    tty = os.ttyname(slave)
                    original = deck.clients(include_session_name=True)[tty]
                    self.assertEqual(original.session_name, "test")
                    session = "R&D #1; 資料 🐇"
                    tmux("rename-session", "-t", first.partition(":")[0], session)
                    renamed = deck.clients(include_session_name=True)[tty]
                    self.assertEqual((renamed.session_name, renamed.identity), (session, original.identity))
                    scoped = deck.state(session="auto")
                    key = scoped["sessionKey"]
                    self.assertEqual(key, renamed.session_key)
                    route = scoped["windows"][0]["pinRoute"]
                    deck.action(route, session=key)
                    new_name = """QA 'home' "$PATH" #{session_name} 🐇;"""
                    self.assertEqual(deck.rename_window(first, new_name, session=key), new_name)
                    for server, ident in [("0-0/" + renamed.session_id, renamed.identity), (key, "0/0")]:
                        with self.assertRaisesRegex(ValueError, "changed"):
                            deck.change_session_window(first, server, ident, "wrong window")
                    self.assertEqual(deck.state(session=key)["pinWindows"][0]["name"], new_name)
            finally:
                tmux("kill-server")
                os.close(master)
                os.close(slave)
                if client:
                    client.wait(timeout=5)
