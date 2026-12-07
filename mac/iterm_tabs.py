"""Track iTerm's tabs: list them, find the live tab that a button pinned before a restart leads to, and bring a tab
forward."""
import re
import subprocess
import time
from pathlib import Path
from threading import Lock, Thread

if __package__:
    from . import conversations, tmux
    from .iterm_focus import ItermFocus, MissingTarget, ScriptWorker, SessionStatus
else:
    import conversations, tmux
    from iterm_focus import ItermFocus, MissingTarget, ScriptWorker, SessionStatus

SCRIPT = str(Path(__file__).with_name("iterm.js"))
SESSION_ID = re.compile(conversations.UUID)


class ItermTabs:
    def __init__(self, names):
        self.names = names
        # The tabs from the last read, by iTerm session ID.
        self.tabs = None
        self.read_at = 0
        self.reading = Lock()
        self.focus = ItermFocus(SCRIPT)
        # Listing tabs has its own worker, so a listing never delays a tap.
        self.reader = ScriptWorker(SCRIPT)
        self.session_status = SessionStatus(SCRIPT)

    def discover(self, clients=None):
        """Read every tab and the tmux client it shows, and return the tabs as the phones list them."""
        rows = self.reader.call({"op": "tabs"}, timeout=10)["tabs"]
        if clients is None:
            try:
                clients = tmux.clients(include_session_name=True)
            except ValueError:
                clients = {}
        named = clients
        if any(not client.session_name for client in clients.values()):
            try:
                # Passed-in clients may lack session names, which identify a tab that shows tmux after a restart.
                named = tmux.clients(include_session_name=True)
            except ValueError:
                named = {}
        items, names = [], {}
        for tab in rows:
            client = clients.get(tab["tty"])
            tab["client"] = client.identity if client else None
            item = {"id": tab["id"], "name": tab["name"], "location": tab["location"], "tmux": client is not None}
            if client and client.session_name:
                item["sessionName"] = client.session_name
            if client and tmux.SESSION_KEY.fullmatch(client.session_key):
                item["sessionKey"] = client.session_key
            items.append(item)
            # A tab is known by the tmux session it shows, or else by a title the person gave it.
            shown = named.get(tab["tty"])
            if shown and shown.session_name:
                tab["tabName"] = ("tmux", shown.session_name)
            elif tab.get("title"):
                tab["tabName"] = ("title", tab["title"])
            if "tabName" in tab:
                names["tab:" + tab["id"].lower()] = tab["tabName"]
        self.names.remember(names)
        self.tabs = {tab["id"]: tab for tab in rows}
        self.read_at = time.monotonic()
        return {"tabs": items}

    def current(self, tab_id, discover=True):
        """Return the live iTerm tab ID for a tab button or a page's tmux tab: its own tab while that exists,
        otherwise the one tab that shows the same tmux session or has the same title. Keep the ID when nothing
        matches, so the usual notice explains."""
        if not tab_id:
            return tab_id
        name = None
        for attempt in range(2):
            live = {key.lower(): key for key in self.tabs or {}}
            if tab_id.lower() in live:
                return live[tab_id.lower()]
            name = name or self.names.name("tab:" + tab_id.lower())
            if not name:
                return tab_id
            found = [key for key, tab in (self.tabs or {}).items() if tab.get("tabName") == name]
            if len(found) == 1:
                return found[0]
            # The tab list may predate the restart. Read it again, at most every 15 seconds.
            if attempt or not discover or time.monotonic() - self.read_at < 15 or self.reading.locked():
                return tab_id
            try:
                with self.reading:
                    self.discover()
            except (OSError, ValueError, subprocess.SubprocessError):
                return tab_id
        return tab_id

    def former_routes(self):
        """Return {old tab route: live tab route} for tabs remembered from before an iTerm restart that a tap leads
        to now: the one live tab that shows the same tmux session or has the same title."""
        named = {}
        for key, tab in (self.tabs or {}).items():
            if "tabName" in tab:
                named.setdefault(tab["tabName"], []).append(key)
        live = {key.lower() for key in self.tabs or {}}
        return {"/tab/" + key[len("tab:"):].upper(): "/tab/" + named[name][0]
                for key, name in self.names.keys("tab:").items()
                if key[len("tab:"):] not in live and len(named.get(name, ())) == 1}

    def shown(self, ids):
        """Return {requested ID: (live ID, tab)} for the requested lowercase tab IDs that lead to a live tab. An
        old or incomplete tab list is read again in the background."""
        tabs = {key.lower(): (key, tab) for key, tab in (self.tabs or {}).items()}
        # A tab button pinned before a restart reports the tab that has its tmux session or title now.
        current = {i: self.current(i, discover=False).lower() for i in ids}
        now = time.monotonic()
        stale = now - self.read_at > (15 if any(i not in tabs for i in current.values()) else 60)
        if stale and not self.reading.locked():
            # Reading iTerm takes a moment, so pinned tabs learn their terminals in the background.
            self.read_at = now
            Thread(target=self.read_quietly, daemon=True).start()
        return {requested: tabs[live] for requested, live in current.items() if live in tabs}

    def read_quietly(self):
        with self.reading:
            try:
                self.discover()
            except (OSError, ValueError, subprocess.SubprocessError):
                pass  # iTerm is closed or slow. Tab buttons show no status until the next read.

    def client_tty(self, source, attached, clients):
        """Return the terminal of the attached tmux client that the source tab shows, or None."""
        if self.tabs is None:
            self.discover(clients)
        tab = self.tabs.get(source)
        client = attached.get(tab["tty"]) if tab else None
        return tab["tty"] if client and client.identity == tab["client"] else None

    def source(self, tty, clients):
        """Return the ID of the tab that shows the tmux client on this terminal."""
        identity = clients[tty].identity
        def match():
            return next((tab["id"] for tab in (self.tabs or {}).values()
                         if tab["tty"] == tty and tab["client"] == identity), None)

        source = match()
        if not source:
            self.discover(clients)
            source = match()
        if not source:
            raise ValueError("No matching iTerm tab. Choose the tab running this tmux session.")
        return source

    def select(self, source):
        """Bring the tab forward, following it across an iTerm restart, and return its terminal."""
        if not SESSION_ID.fullmatch(source):
            raise ValueError("Invalid iTerm session")
        source = self.current(source)
        tab = (self.tabs or {}).get(source)
        try:
            return self.focus.select(source, tab or {})
        except MissingTarget:
            name = self.names.name("tab:" + source.lower())
            if name and name[0] == "tmux":
                raise MissingTarget(f"No iTerm tab shows the tmux session “{name[1]}”.") from None
            if name:
                raise MissingTarget(f"No iTerm tab has the title “{name[1]}”.") from None
            raise

    def close(self):
        self.focus.close()
        self.reader.close()
