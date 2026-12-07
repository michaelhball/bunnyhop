"""Write the companion's replies to the phones' requests, as the real Deck answers them on the stand-in Mac.

The phones' unit tests decode these replies, so a change to a reply's shape fails the phone tests that read it.
test_phone_replies fails while the saved file differs from what the companion sends. Refresh the file from the
repository root with: python3 -m mac.tests.phone_replies
"""
import http.client
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from mac import api, stream
from mac.tests.stand_in import Client, StandIn, Window

FIXTURE = Path(__file__).parent / "fixtures/mac_replies.json"
WORK_TAB = "AAAAAAAA-0000-4000-8000-000000000001"
PLAY_TAB = "AAAAAAAA-0000-4000-8000-000000000002"
LOGS_TAB = "AAAAAAAA-0000-4000-8000-000000000003"
CLOSED_TAB = "AAAAAAAA-0000-4000-8000-000000000009"
CHAT = "cccccccc-1111-4111-8111-0123456789ab"
SESSION = "dddddddd-2222-4222-8222-0123456789ab"
OPENCODE = "ses_" + "Op3nC0de" * 3 + "Ab"
FOCUS = "app,com.googlecode.iterm2,tmux"


class DirectRequest(api.Handler):
    """The companion's request handler, given one request directly instead of reading it from a socket."""

    def __init__(self, server, method, path, headers, body):
        self.server, self.command, self.path = server, method, path
        self.request_version, self.requestline = "HTTP/1.1", f"{method} {path} HTTP/1.1"
        self.client_address = ("192.168.1.20", 50000)
        self.headers = http.client.HTTPMessage()
        for key, value in headers.items():
            self.headers[key] = value
        data = json.dumps(body).encode() if body is not None else b""
        if data:
            self.headers["Content-Length"] = str(len(data))
        self.rfile, self.wfile = io.BytesIO(data), io.BytesIO()
        self.close_connection = False

    def authorized(self):
        return True

    def answer(self):
        self.handle_api(self.command == "POST")
        head, _, body = self.wfile.getvalue().partition(b"\r\n\r\n")
        return int(head.split()[1]), json.loads(body)


def work_mac():
    """Two tmux sessions shown in two iTerm tabs, a third tab running a program, and agents in windows and apps."""
    mac = StandIn("iTerm")
    mac.tmux.sessions = {"$0": "work", "$1": "play"}
    mac.tmux.windows = [
        Window("$0", "@1", 0, "editor", tty="/dev/ttys101"),
        Window("$0", "@2", 1, "api", command="claude", tty="/dev/ttys102"),
        Window("$0", "@3", 2, "review", command="codex", title="[ ! ] Action Required | Plan | api", tty="/dev/ttys103"),
        Window("$0", "@4", 3, "tests", command="python3", tty="/dev/ttys104"),
        Window("$1", "@5", 0, "notes", tty="/dev/ttys105"),
    ]
    mac.tmux.clients = [Client("/dev/ttys001", "$0", "@1", "501/7"), Client("/dev/ttys002", "$1", "@5", "502/8")]
    mac.tabs = [dict(id=tab, tty=tty, name=name, title="", windowId=1, tabIndex=index, location=f"Window 1 · Tab {index + 1}")
                for index, (tab, tty, name) in enumerate([(WORK_TAB, "/dev/ttys001", "tmux"),
                                                         (PLAY_TAB, "/dev/ttys002", "tmux"),
                                                         (LOGS_TAB, "/dev/ttys003", "tail")])]
    mac.window_status["@2"] = "waiting"
    mac.programs.update({"/dev/ttys104": "python3", "/dev/ttys003": "python3"})
    mac.chats[CHAT] = "busy"
    mac.sessions[SESSION] = "waiting"
    mac.opencode[OPENCODE] = "idle"
    mac.front_terminal = "/dev/ttys001"
    return mac


def replies():
    """Each named request and the companion's status and reply."""
    work = {"X-Bunny-Hop-Source": WORK_TAB, "X-Bunny-Hop-Session": "42-100/$0"}
    result = {}
    with work_mac() as mac, patch.object(api, "MAC_VERSION", "1.0.0"):
        server = SimpleNamespace(deck=mac.deck)

        def ask(name, method, path, headers=None, body=None):
            status, reply = DirectRequest(server, method, path, headers or {}, body).answer()
            result[name] = {"request": {"method": method, "path": path, "headers": headers or {}, "body": body},
                            "status": status, "reply": reply}

        ask("tabs", "GET", "/tabs")
        ask("state", "GET", "/state", {**work, "X-Bunny-Hop-Focus": FOCUS, "X-Bunny-Hop-Codex": CHAT,
                                       "X-Bunny-Hop-Claude-Code": SESSION, "X-Bunny-Hop-Tabs": LOGS_TAB.lower(),
                                       "X-Bunny-Hop-OpenCode": OPENCODE})
        ask("chooseSession", "GET", "/state", {"X-Bunny-Hop-Session": "auto"})
        ask("focus", "GET", "/focus", {"X-Bunny-Hop-Focus": FOCUS})
        # A stream's first line, and the line after Claude Code in the api window starts working.
        page = {"source": WORK_TAB, "session": "42-100/$0", "live": True,
                "routes": ["/tmux/42-100/$0:@2", "/tmux/42-100/$1:@5", f"/chat/codex/{CHAT}",
                           f"/chat/claude-code/{SESSION}", f"/chat/opencode/{OPENCODE}", f"/tab/{LOGS_TAB}",
                           "/apps/com.apple.Notes"]}
        subscription = stream.Subscription.parse(page)
        first = stream.snapshot(mac.deck, subscription)
        mac.window_status["@2"] = "busy"
        change = stream.changes(first, stream.snapshot(mac.deck, subscription))
        mac.window_status["@2"] = "waiting"
        result["stream"] = {"request": {"method": "POST", "path": "/stream", "headers": {}, "body": page},
                            "status": 200, "reply": [{"macVersion": api.MAC_VERSION, **first}, change]}
        # A live page that has no tmux session yet.
        unset = {"live": True}
        result["streamChooseSession"] = {
            "request": {"method": "POST", "path": "/stream", "headers": {}, "body": unset}, "status": 200,
            "reply": [{"macVersion": api.MAC_VERSION, **stream.snapshot(mac.deck, stream.Subscription.parse(unset))}]}
        ask("hop", "POST", "/tmux/42-100/$0:@2", work)
        ask("rename", "POST", "/tmux/42-100/$0:@1/rename", {**work, "Content-Type": "application/json"},
            {"name": "server"})
        mac.tmux.windows = [window for window in mac.tmux.windows if window.window != "@4"]
        ask("missingWindow", "POST", "/tmux/42-100/$0:@4", work)
        ask("missingTab", "POST", "/tab/" + CLOSED_TAB)
    return result


def text(value):
    return json.dumps(value, indent=1, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    FIXTURE.parent.mkdir(exist_ok=True)
    FIXTURE.write_text(text(replies()))
    print(f"Wrote {FIXTURE}")
