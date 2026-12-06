import unittest

from mac.iterm_focus import MissingTarget
from mac.tests.stand_in import Client, StandIn, Window

WORK_TAB = "AAAAAAAA-0000-4000-8000-000000000001"


def work_mac():
    mac = StandIn()
    mac.tmux.sessions = {"$0": "work"}
    mac.tmux.windows = [Window("$0", "@1", 0, "editor", tty="/dev/ttys101"),
                        Window("$0", "@2", 1, "logs", command="python3", tty="/dev/ttys102")]
    mac.tmux.clients = [Client("/dev/ttys001", "$0", "@1", "501/7")]
    mac.tabs = [{"id": WORK_TAB, "tty": "/dev/ttys001", "name": "tmux", "title": "", "windowId": 1, "tabIndex": 0,
                 "location": "Window 1 · Tab 1"}]
    return mac


class StandInTest(unittest.TestCase):
    def test_a_live_page_shows_its_session_with_agent_and_program_status(self):
        with work_mac() as mac:
            mac.window_status["@1"] = "waiting"
            mac.programs["/dev/ttys102"] = "python3"
            state = mac.deck.state(WORK_TAB)
        self.assertEqual(state["sessionKey"], "42-100/$0")
        self.assertEqual([(w["name"], w["active"], w.get("agentStatus"), w.get("agent")) for w in state["windows"]],
                         [("editor", True, "waiting", "claude"), ("logs", False, "busy", "program")])
        self.assertEqual([pin["pinRoute"] for pin in state["pinWindows"]], ["/tmux/42-100/$0:@1", "/tmux/42-100/$0:@2"])

    def test_a_tap_selects_the_window_and_a_rename_keeps_every_character(self):
        with work_mac() as mac:
            mac.deck.action("/tmux/42-100/$0:@2", WORK_TAB, "42-100/$0")
            self.assertEqual(mac.tmux.clients[0].window, "@2")
            name = "R&D #1; 資料 🐇 \"two\""
            self.assertEqual(mac.deck.rename_window("$0:@2", name, WORK_TAB, "42-100", "42-100/$0"), name)
            self.assertEqual(mac.tmux.window("$0:@2").name, name)
            mac.deck.action.assert_called_once_with("/tmux/42-100/$0:@2", WORK_TAB, "42-100/$0")

    def test_buttons_follow_same_named_windows_after_tmux_restarts(self):
        with work_mac() as mac:
            old = mac.deck.state(WORK_TAB)
            mac.tmux.restart("43-200")
            mac.tmux.sessions = {"$3": "work"}
            mac.tmux.windows = [Window("$3", "@9", 1, "logs", tty="/dev/ttys202"),
                                Window("$3", "@8", 0, "editor", tty="/dev/ttys201")]
            mac.tmux.clients = [Client("/dev/ttys001", "$3", "@8", "502/9")]
            new = mac.deck.state(WORK_TAB, old["sessionKey"])
            self.assertEqual(new["sessionKey"], "43-200/$3")
            path, source, session = mac.deck.follow_restart("/tmux/42-100/$0:@2", WORK_TAB, old["sessionKey"])
            mac.deck.action(path, source, session)
            self.assertEqual(mac.tmux.clients[0].window, "@9")

    def test_a_closed_window_or_tab_is_reported_missing(self):
        with work_mac() as mac:
            mac.tmux.windows.pop()
            with self.assertRaisesRegex(ValueError, "can't find window"):
                mac.deck.action("/tmux/42-100/$0:@2", WORK_TAB, "42-100/$0")
            with self.assertRaises(MissingTarget):
                mac.deck.action("/tab/BBBBBBBB-0000-4000-8000-000000000002")


if __name__ == "__main__":
    unittest.main()
