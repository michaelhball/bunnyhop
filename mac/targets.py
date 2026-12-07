"""The targets a phone's buttons open, each read once from the button's route. Each target gives its route back."""
import re
from dataclasses import dataclass

if __package__:
    from . import conversations, opencode, slack_targets, tmux
else:
    import conversations, opencode, slack_targets, tmux

UUID = re.compile(conversations.UUID)
# A Mac app's bundle ID, or a process key for an app without one.
APP_ID = re.compile(r"[a-zA-Z0-9._-]{1,255}")
SLACK_VIEWS = ("todos", "unread-activity", "unread-threads")
DICTATION_VERBS = ("start", "start-send", "keep", "finish", "stop")


@dataclass(frozen=True)
class TmuxWindow:
    """A tmux window, by the tmux server it runs on and its session and window IDs ($1:@2)."""
    server: str
    window: str

    @property
    def route(self):
        return f"/tmux/{self.server}/{self.window}"

    @property
    def session_key(self):
        return f"{self.server}/{self.window.partition(':')[0]}"


@dataclass(frozen=True)
class Rename:
    """A new name for a tmux window."""
    window: TmuxWindow

    @property
    def route(self):
        return self.window.route + "/rename"


@dataclass(frozen=True)
class ItermTab:
    """An iTerm tab, by the ID of its session."""
    id: str

    @property
    def route(self):
        return "/tab/" + self.id


@dataclass(frozen=True)
class Chat:
    """A conversation in a Mac app: a Codex chat, a Claude chat, or a Claude Code or OpenCode session."""
    kind: str
    id: str

    @property
    def route(self):
        return f"/chat/{self.kind}/{self.id}"


@dataclass(frozen=True)
class SlackView:
    """Slack's To-dos, unread activity, or unread threads."""
    view: str

    @property
    def route(self):
        return "/slack/" + self.view


@dataclass(frozen=True)
class SlackChannel:
    team: str
    channel: str

    @property
    def route(self):
        return f"/slack/channel/{self.team}/{self.channel}"


@dataclass(frozen=True)
class MacApp:
    """A Mac app, or one of its windows or browser tabs when item is given."""
    app: str
    item: str | None = None

    @property
    def route(self):
        return f"/apps/{self.app}" + (f"/{self.item}" if self.item else "")


@dataclass(frozen=True)
class Recording:
    """A step of a dictation recording: start, start-send, keep, finish, or stop."""
    token: str
    verb: str

    @property
    def route(self):
        return f"/mic/{self.token}/{self.verb}"


def parse(route):
    """Return the target a button's route opens. Raise ValueError for a route no button can have."""
    parts = route.split("/")
    if pinned := tmux.PINNED_WINDOW.fullmatch(route):
        return TmuxWindow(pinned[1], pinned[2])
    if renamed := tmux.PINNED_RENAME.fullmatch(route):
        return Rename(TmuxWindow(renamed[1], renamed[2]))
    if route.startswith("/mic/"):
        if len(parts) != 4 or not UUID.fullmatch(parts[2]) or parts[3] not in DICTATION_VERBS:
            raise ValueError("Invalid dictation request")
        return Recording(parts[2].lower(), parts[3])
    if route.startswith("/slack/channel/"):
        if not (channel := re.fullmatch(f"/slack/channel/({slack_targets.TEAM})/({slack_targets.CHANNEL})", route)):
            raise ValueError("Invalid Slack channel")
        return SlackChannel(channel[1], channel[2])
    if route.startswith("/slack/") and parts[2:] and parts[2] in SLACK_VIEWS and len(parts) == 3:
        return SlackView(parts[2])
    if route.startswith("/chat/"):
        ids = opencode.SESSION_ID if parts[2:3] == ["opencode"] else UUID
        if len(parts) != 4 or parts[2] not in conversations.ROUTES or not ids.fullmatch(parts[3]):
            raise ValueError("Invalid conversation")
        return Chat(parts[2], parts[3])
    if route.startswith("/tab/"):
        if not UUID.fullmatch(route[len("/tab/"):]):
            raise ValueError("Invalid iTerm session")
        return ItermTab(route[len("/tab/"):])
    if route.startswith("/apps/"):
        if len(parts) not in (3, 4) or not all(APP_ID.fullmatch(key) for key in parts[2:]):
            raise ValueError("Invalid app destination")
        return MacApp(*parts[2:])
    raise ValueError("Unknown action")
