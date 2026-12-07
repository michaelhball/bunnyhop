"""A stand-in Mac for tests: the companion's real Deck over a stand-in tmux server, iTerm, Mac apps, and agents.

Tests that drive the Deck, including the phone UI tests through the companion's own HTTP handler, get replies in
exactly the shape the real Mac sends. Only what a test machine cannot provide is replaced: the tmux server, iTerm,
the scripts that control Mac apps, and the agents' status.
"""
import re
import shlex
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from unittest.mock import Mock, patch

from mac import bunny_hop, commands
from mac.dictation import Dictation
from mac.iterm_focus import MissingTarget

VARIABLE = re.compile(r"#\{(\w+)\}")


@dataclass
class Window:
    session: str
    window: str
    index: int
    name: str
    command: str = "zsh"
    title: str = ""
    tty: str = ""


@dataclass
class Client:
    tty: str
    session: str
    window: str
    identity: str


@dataclass
class Tmux:
    """A tmux server that answers the commands the Deck sends, filling in tmux's #{...} fields."""

    server: str = "42-100"
    sessions: dict = field(default_factory=dict)
    windows: list = field(default_factory=list)
    clients: list = field(default_factory=list)

    def restart(self, server):
        """Start again as a new server, as after a Mac restart: new IDs, attached clients gone."""
        self.server, self.windows, self.clients = server, [], []

    def window(self, target):
        session, _, window = target.partition(":")
        return next((w for w in self.windows if w.session == session and w.window == window), None)

    def values(self, window=None, client=None):
        pid, _, start = self.server.partition("-")
        values = {"pid": pid, "start_time": start}
        if client:
            window = window or self.window(f"{client.session}:{client.window}")
            client_pid, _, created = client.identity.partition("/")
            values.update(client_tty=client.tty, client_pid=client_pid, client_created=created,
                          client_session=self.sessions.get(client.session, ""))
        if window:
            values.update(session_id=window.session, window_id=window.window, window_index=str(window.index),
                          session_name=self.sessions.get(window.session, ""), window_name=window.name,
                          pane_current_command=window.command, pane_id="%" + window.window[1:], pane_tty=window.tty,
                          pane_title=window.title)
        return values

    @staticmethod
    def expand(text, values):
        return VARIABLE.sub(lambda match: values.get(match[1], ""), text)

    def __call__(self, *args):
        """Run a tmux command line, where ";" separates commands, and return its output as tmux prints it."""
        output, command = [], []
        for arg in [*args, ";"]:
            if arg != ";":
                command.append(arg)
            elif command:
                output += self.run(command)
                command = []
        return "\n".join(output)

    def run(self, command):
        name, options = command[0], command[1:]
        if name == "list-clients":
            return [self.expand(options[options.index("-F") + 1], self.values(client=c)) for c in self.clients]
        if name == "list-windows":
            return [self.expand(options[options.index("-F") + 1], self.values(window=w)) for w in self.windows]
        if name == "display-message":
            target = options[options.index("-t") + 1] if "-t" in options else None
            window = self.window(target) if target else None
            if target and not window:
                raise ValueError(f"can't find window: {target}")
            return [self.expand(options[-1], self.values(window=window))]
        if name == "if-shell":
            return self.if_shell(options)
        if name == "select-window":
            window = self.window(options[options.index("-t") + 1])
            for client in self.clients:
                if client.session == window.session:
                    client.window = window.window
            return []
        if name == "rename-window":
            window = self.window(options[options.index("-t") + 1])
            # The Deck writes the name as octal escapes and doubles a literal #, which tmux reads back as one.
            encoded = options[-1]
            window.name = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), encoded.encode()).decode()
            window.name = window.name.replace("##", "#")
            return []
        raise ValueError(f"The stand-in tmux does not know {name}.")

    def if_shell(self, options):
        # The Deck's condition names the server and session, and the client that must show that session.
        condition, commands = options[-2], options[-1]
        session = re.search(r"\{pid\}-#\{start_time\}/#\{session_id\},([^}]*)\}", condition)
        identity = re.search(r"#\{client_created\},([^}]*)\}", condition)
        server, _, session_id = session[1].partition("/")
        if server != self.server or not any(c.session == session_id and c.identity == identity[1] for c in self.clients):
            return []
        output = self.__call__(*shlex.split(commands))
        return output.split("\n") if output else []


@contextmanager
def serving(server):
    """Answer the companion server's requests on a background thread until the block ends, then close it."""
    with server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


class StandIn:
    """The real Deck with a stand-in tmux server, iTerm tabs, Mac apps, and agent status. Use it as a context
    manager: inside, the Deck's tmux commands reach the stand-in tmux."""

    def __init__(self, terminal="iTerm"):
        self.tmux = Tmux()
        self.tabs = []           # iTerm tabs: dict(id, tty, name, title, windowId, tabIndex, location)
        self.apps = []           # open Mac apps: dict(id, name, running), with "windows" and "tabs" lists for pickers
        self.focus_routes = []   # routes the Mac app in front shows
        self.front_terminal = None  # the terminal of the iTerm tab in front, while iTerm is in front
        self.window_status = {}  # tmux window ID -> Claude Code's status in it
        self.programs = {}       # terminal -> program in front
        self.chats = {}          # Codex chat ID -> status
        self.sessions = {}       # Claude Code session ID -> status
        self.opencode = {}       # OpenCode session ID -> status
        self.recordings = []     # dictation steps sent to Superwhisper
        self.lock = threading.Lock()
        self.deck = bunny_hop.Deck(terminal)
        deck = self.deck
        deck.iterm.focus = SimpleNamespace(select=self.select_tab, close=lambda: None)
        deck.iterm.reader = SimpleNamespace(call=lambda request, timeout=None: {"tabs": [dict(t) for t in self.tabs]},
                                            close=lambda: None)
        deck.mac_apps = SimpleNamespace(call=self.mac_app, try_call=self.mac_app, close=lambda: None)
        deck.focus_observer = SimpleNamespace(call=self.front, close=lambda: None)
        deck.claude.snapshot = lambda terminals: {
            identity: self.window_status[window.window] for tty, identity in terminals.items()
            for window in self.tmux.windows if window.tty == tty and window.window in self.window_status}
        deck.claude.by_terminal = lambda ttys: {}
        deck.claude.by_session = lambda: {}
        deck.programs.snapshot = lambda ttys: {tty: self.programs[tty] for tty in ttys if tty in self.programs}
        deck.iterm.session_status.snapshot = lambda places: {}
        deck.codex.snapshot = lambda wanted: {k: v for k, v in self.chats.items() if wanted is None or k in wanted}
        deck.claude_code_activity = lambda wanted: {k: v for k, v in self.sessions.items() if wanted is None or k in wanted}
        deck.opencode = SimpleNamespace(by_session=lambda wanted: {k: v for k, v in self.opencode.items()
                                                                     if wanted is None or k in wanted},
                                        by_title=lambda title: None, shown_in_app=lambda title: None)
        # Superwhisper's record steps and its keyboard shortcuts both land in recordings, in order.
        deck.dictation = Dictation(self.recordings.append, self.recordings.append)
        # Tests check the taps and renames that reach the Deck. Setting a side effect makes the next ones fail.
        deck.action = Mock(wraps=deck.action)
        deck.rename_window = Mock(wraps=deck.rename_window)
        self.patches = [patch.object(commands, "run", self.run)]

    def __enter__(self):
        for each in self.patches:
            each.start()
        return self

    def __exit__(self, *exc):
        for each in reversed(self.patches):
            each.stop()
        self.deck.dictation.close()

    def run(self, binary, *args):
        if binary != "tmux":
            raise ValueError(f"The stand-in Mac does not run {binary}.")
        with self.lock:
            return self.tmux(*args)

    def front(self, request, timeout=None):
        """What the Mac shows in front: the routes of the front app's view, and iTerm's front terminal."""
        with self.lock:
            focus = {"routes": list(self.focus_routes)}
            if self.front_terminal:
                focus["tty"] = self.front_terminal
            return focus

    def select_tab(self, source, tab):
        tab = next((t for t in self.tabs if t["id"] == source), None)
        if not tab:
            raise MissingTarget("That iTerm tab has closed.")
        return tab["tty"]

    def mac_app(self, request, timeout=None):
        op = request.get("op")
        if op == "apps":
            return {"items": [{k: v for k, v in app.items() if k not in ("windows", "tabs")} for app in self.apps]}
        app = next((a for a in self.apps if a["id"] == request.get("app")), None)
        if op == "icon":
            return {"png": ""}
        if op == "windows":
            return {"items": list(app.get("windows", []))}
        if op == "browserTabs":
            return {"items": [dict(t) for t in app.get("tabs", [])]}
        if op in ("focus", "chat", "slackView"):
            if not app or not app.get("running", True):
                raise ValueError("This app is closed. Open it on your Mac to use this button.")
            return {}
        raise ValueError(f"The stand-in Mac does not answer {op}.")
