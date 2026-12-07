"""The HTTP API the phones call: it checks each request and answers it from the Deck."""
import hashlib
import json
import plistlib
import re
from http.server import BaseHTTPRequestHandler
from pathlib import Path

if __package__:
    from . import commands, conversations, opencode, slack_targets, stream, tmux
    from .bunny_hop import SLACK
    from .targets import APP_ID, UUID as SESSION_ID
    from .iterm_focus import MissingTarget
else:
    import commands, conversations, opencode, slack_targets, stream, tmux
    from bunny_hop import SLACK
    from targets import APP_ID, UUID as SESSION_ID
    from iterm_focus import MissingTarget


def companion_version():
    """Return the version in the companion's Info.plist: in mac/app beside this file, or in the app's Contents."""
    here = Path(__file__).resolve().parent
    for plist in (here / "app/Info.plist", here.parent.parent / "Info.plist"):
        if plist.is_file():
            with plist.open("rb") as file:
                return plistlib.load(file).get("CFBundleShortVersionString", "")
    return ""


MAC_VERSION = companion_version()


def watch_ids(headers, pattern, lower=True):
    """Read the IDs of the buttons a phone shows from one comma-separated header: none, "all", or up to 96 IDs.
    Chat, session, and tab IDs are compared in lowercase. OpenCode session IDs are case-sensitive."""
    if not headers:
        return frozenset()
    if headers == ["all"]:
        return None
    ids = (headers[0].lower() if lower else headers[0]).split(",")
    if len(headers) != 1 or len(ids) > 96 or not all(pattern.fullmatch(s) for s in ids):
        raise ValueError("Invalid button selection")
    return frozenset(ids)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    timeout = 15

    def log_message(self, *args):
        pass

    def reply(self, status, value):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def authorized(self):
        """Whether the request carries a paired device's token. The companion's LAN handler checks it."""
        raise NotImplementedError

    def handle_api(self, post):
        if not self.authorized():
            self.close_connection = True
            return self.reply(401, {"error": "Check the pairing code shown on the Mac."})
        rename = tmux.PINNED_RENAME.fullmatch(self.path) if post else None
        subscribe = post and self.path == "/stream"
        # A rename carries the window's new name, and a stream the page the phone shows. Other requests have no body.
        limit = 2048 if rename else 9999 if subscribe else 0
        what = "window name" if rename else "subscription"
        lengths = self.headers.get_all("Content-Length", [])
        length = lengths[0] if lengths else "0"
        if ("Transfer-Encoding" in self.headers or len(lengths) > 1 or not re.fullmatch(r"[0-9]{1,4}", length)
                or (limit and not 0 < int(length) <= limit) or (not limit and length != "0")):
            self.close_connection = True
            return self.reply(400, {"error": "Invalid request length"})
        try:
            if limit:
                body = self.rfile.read(int(length))
                if len(body) != int(length):
                    self.close_connection = True
                    raise ValueError(f"Incomplete {what}")
                if self.headers.get_content_type() != "application/json":
                    raise ValueError(f"Expected a JSON {what}")
                try:
                    data = json.loads(body.decode("utf-8"))
                except (ValueError, RecursionError):
                    raise ValueError(f"Invalid {what}") from None
                if rename and (not isinstance(data, dict) or set(data) != {"name"}):
                    raise ValueError("Expected a window name")
            if subscribe:
                return self.serve_stream(stream.Subscription.parse(data))
            source = self.headers.get("X-Bunny-Hop-Source")
            if source and not SESSION_ID.fullmatch(source):
                raise ValueError("Invalid tmux source")
            keys = self.headers.get_all("X-Bunny-Hop-Session", [])
            session = keys[0] if keys else None
            if len(keys) > 1 or (session is not None and session != "auto" and not tmux.SESSION_KEY.fullmatch(session)):
                raise ValueError("Invalid tmux session")
            if post:
                with self.server.deck.action_lock:
                    # A queued or partially read request can outlive a Mac-side disconnect.
                    if not self.authorized():
                        self.close_connection = True
                        return self.reply(401, {"error": "The Mac disconnected this phone."})
                    if rename:
                        response = {"name": self.server.deck.rename(self.path, data["name"], source)}
                    else:
                        self.server.deck.tap(self.path, source)
                        response = {}
                self.reply(200, response)
            elif self.path in ("/state", "/focus"):
                details = self.headers.get("X-Bunny-Hop-Focus", "")
                if details and (len(details) > 4096 or not re.fullmatch(r"[a-zA-Z0-9._,-]+", details)):
                    raise ValueError("Invalid focus request")
                if self.path == "/focus":
                    return self.reply(200, {"focusRoutes": self.server.deck.focus_routes(details.split(","))})
                wanted = watch_ids(self.headers.get_all("X-Bunny-Hop-Codex", []), SESSION_ID)
                sessions = watch_ids(self.headers.get_all("X-Bunny-Hop-Claude-Code", []), SESSION_ID)
                tabs = watch_ids(self.headers.get_all("X-Bunny-Hop-Tabs", []), SESSION_ID)
                openers = watch_ids(self.headers.get_all("X-Bunny-Hop-OpenCode", []), opencode.SESSION_ID, lower=False)
                if details:
                    state = self.server.deck.state(source, session or "auto", focus=details.split(","))
                else:
                    state = self.server.deck.state(source, session or "auto")
                # Phones compare this with the companion version they need and ask for an update when it is older.
                state["macVersion"] = MAC_VERSION
                if wanted is None or wanted:
                    state["codexActivity"] = self.server.deck.codex.snapshot(wanted)
                if sessions is None or sessions:
                    state["claudeCodeActivity"] = self.server.deck.claude_code_activity(sessions)
                if tabs:
                    state["tabActivity"] = self.server.deck.tab_activity(tabs)
                if openers is None or openers:
                    state["openCodeActivity"] = self.server.deck.opencode.by_session(openers)
                self.reply(200, state)
            elif self.path == "/apps" or self.path.startswith("/apps/"):
                self.reply(200, self.server.deck.list_apps(self.path))
            elif (icon := re.fullmatch(r"/icons/(" + APP_ID.pattern + ")", self.path)):
                self.reply(200, self.server.deck.mac_apps.call({"op": "icon", "app": icon[1]}))
            elif self.path in ("/slack/current", "/slack/clipboard"):
                def current():
                    return self.server.deck.mac_apps.call({"op": "slackLocation", "app": SLACK})
                if self.path == "/slack/current":
                    location = current()
                    target = slack_targets.channel_link(location["url"], lambda: location["team"])
                    target["name"] = location["name"]
                else:
                    target = slack_targets.channel_link(commands.run("pbpaste"), lambda: current()["team"])
                self.reply(200, target)
            elif self.path == "/chats/codex":
                self.reply(200, {"items": conversations.recent_codex()})
            elif self.path == "/chats/claude-code":
                self.reply(200, {"items": conversations.recent_claude_code()})
            elif self.path == "/chats/opencode":
                self.reply(200, {"items": opencode.recent()})
            elif self.path == "/chats/clipboard":
                self.reply(200, conversations.chat_target(commands.run("pbpaste")))
            elif self.path == "/tabs":
                self.reply(200, self.server.deck.iterm.discover())
            else:
                self.reply(404, {"error": "Unknown route"})
        except MissingTarget as exc:
            # The button's target is gone. Phones offer to pick the target again.
            self.reply(410, {"error": str(exc), "missing": True})
        except ValueError as exc:
            self.reply(400, {"error": str(exc)})

    def serve_stream(self, subscription):
        """Answer with the state of the phone's page, then each change, one JSON object per line, until the phone
        closes the connection, opens another stream, or is disconnected on the Mac."""
        owner = hashlib.sha256(self.headers.get("Authorization", "").encode()).hexdigest()
        current = self.server.deck.streams.open(owner)
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()

        def write(value):
            self.wfile.write(json.dumps(value).encode() + b"\n")
            self.wfile.flush()
        try:
            stream.serve(self.server.deck, subscription, MAC_VERSION, write, lambda: current() and self.authorized())
        except OSError:
            pass  # The phone closed the connection or stopped reading.

    def do_GET(self):
        self.handle_api(False)

    def do_POST(self):
        self.handle_api(True)
