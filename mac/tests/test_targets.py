import unittest

from mac import targets

CHAT = "0a1b2c3d-0000-4000-8000-00000000000a"


class TargetsTest(unittest.TestCase):
    def test_each_kind_of_button_reads_as_its_target_and_gives_its_route_back(self):
        for route, target in [
            ("/tmux/41-100/$1:@2", targets.TmuxWindow("41-100", "$1:@2")),
            ("/tmux/41-100/$1:@2/rename", targets.Rename(targets.TmuxWindow("41-100", "$1:@2"))),
            (f"/tab/{CHAT}", targets.ItermTab(CHAT)),
            (f"/chat/codex/{CHAT}", targets.Chat("codex", CHAT)),
            ("/chat/opencode/ses_0123456789abcdefghijABCDEF", targets.Chat("opencode", "ses_0123456789abcdefghijABCDEF")),
            ("/slack/unread-threads", targets.SlackView("unread-threads")),
            ("/slack/channel/T0123/C0456", targets.SlackChannel("T0123", "C0456")),
            ("/apps/com.apple.Notes", targets.MacApp("com.apple.Notes")),
            ("/apps/com.brave.Browser/tab_42_123.000_7", targets.MacApp("com.brave.Browser", "tab_42_123.000_7")),
            (f"/mic/{CHAT}/start-send", targets.Recording(CHAT, "start-send")),
        ]:
            self.assertEqual(targets.parse(route), target, route)
            self.assertEqual(target.route, route)

    def test_a_route_no_button_can_have_is_refused_with_what_is_wrong(self):
        for route, error in [
            ("/tmux/41-100/$1", "Unknown action"),
            ("/tab/not-a-tab", "Invalid iTerm session"),
            ("/chat/opencode/" + CHAT, "Invalid conversation"),
            ("/chat/mail/" + CHAT, "Invalid conversation"),
            ("/slack/drafts", "Unknown action"),
            ("/slack/channel/T0123/D0456", "Invalid Slack channel"),
            ("/apps/com.apple.Notes/a/b", "Invalid app destination"),
            ("/apps/two words", "Invalid app destination"),
            (f"/mic/{CHAT}/pause", "Invalid dictation request"),
            ("/state", "Unknown action"),
        ]:
            with self.assertRaisesRegex(ValueError, error, msg=route):
                targets.parse(route)

    def test_a_recording_reads_its_token_in_lowercase(self):
        self.assertEqual(targets.parse(f"/mic/{CHAT.upper()}/stop"), targets.Recording(CHAT, "stop"))


if __name__ == "__main__":
    unittest.main()
