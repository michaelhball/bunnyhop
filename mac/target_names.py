"""Remember the names behind the routes of tmux windows, iTerm tabs, and browser tabs and windows, and behind tmux
session keys, so buttons survive restarts.

tmux, iTerm, and browsers give every window, session, and tab a new ID when they start again, and a button keeps the
route it was pinned with. This memory keeps the names behind each route it sees, under the route itself: a tmux
window's session name, window name, and position; an iTerm tab's own title or the tmux session it shows; a browser
tab's address and position, a browser window's given name and tab addresses, and another app window's title. A tmux
session's name is kept under session:<session key>. A button whose target is gone finds the target that has the same
names now.
"""
import json
import time
from pathlib import Path
from threading import Event, Lock, Thread

if __package__:
    from .files import atomic_write
else:
    from files import atomic_write

# Names that no button has used, and no live target has had, for this long are forgotten.
KEEP_FOR = 90 * 24 * 3600
# Seeing a name again refreshes its age at most this often, so polling does not rewrite the file.
REFRESH_AFTER = 24 * 3600
SAVE_EVERY = 10
# Status and outlines follow buttons from this many earlier tmux servers. A tap follows any remembered button.
EARLIER_SERVERS = 3


def route_key(key):
    """Return the key for a name saved by an older companion, which named targets by kind and ID
    (window:41-100/$1:@2, tab:<lowercase iTerm ID>, app:<app>/<item>)."""
    kind, _, rest = key.partition(":")
    if kind == "window":
        return "/tmux/" + rest
    if kind == "tab":
        return "/tab/" + rest.upper()
    if kind == "app":
        return "/apps/" + rest
    return key


class TargetNames:
    """Names behind IDs, saved to disk by a background thread every few seconds so requests never wait on a write."""

    def __init__(self, path=None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self.lock = Lock()
        self.names = {}
        self.servers = {}
        self.dirty = False
        self.saved_at = 0
        self.saver = None
        self.stopped = Event()
        if self.path and self.path.exists():
            try:
                saved = json.loads(self.path.read_text())
                self.names = {route_key(key): value for key, value in saved.get("names", {}).items()
                              if isinstance(value, list) and len(value) >= 2}
                self.servers = {key: value for key, value in saved.get("servers", {}).items()
                                if isinstance(value, (int, float))}
            except (OSError, ValueError, AttributeError):
                pass  # A damaged file costs only the names it held.

    def remember(self, names, server=None):
        """Store {route: [name, ...]} for targets seen alive, and the tmux server they belong to."""
        now = self.clock()
        with self.lock:
            for key, parts in names.items():
                entry = self.names.get(key)
                if entry is None or entry[:-1] != list(parts) or now - entry[-1] > REFRESH_AFTER:
                    self.names[key] = [*parts, now]
                    self.dirty = True
            if server and now - self.servers.get(server, 0) > REFRESH_AFTER:
                self.servers[server] = now
                self.dirty = True
            self._start_saver()

    def name(self, key):
        """Return the remembered name parts for a route, or None. Looking a name up keeps it from being forgotten."""
        with self.lock:
            entry = self.names.get(key)
            if entry is None:
                return None
            now = self.clock()
            if now - entry[-1] > REFRESH_AFTER:
                entry[-1] = now
                self.dirty = True
                self._start_saver()
            return tuple(entry[:-1])

    def _start_saver(self):
        # Callers hold the lock. The first change starts the thread that saves changes every SAVE_EVERY seconds.
        if self.path and self.saver is None:
            self.saver = Thread(target=self._save_periodically, daemon=True)
            self.saver.start()

    def _save_periodically(self):
        while not self.stopped.wait(SAVE_EVERY):
            self.save()

    def close(self):
        """Stop the background saver and save what changed since its last save."""
        self.stopped.set()
        self.save(force=True)

    def keys(self, prefix):
        """Return {route: name parts} for every remembered route that starts with prefix."""
        with self.lock:
            return {key: tuple(entry[:-1]) for key, entry in self.names.items() if key.startswith(prefix)}

    def earlier_servers(self, current):
        """Return the most recently seen tmux servers other than the current one."""
        with self.lock:
            ordered = sorted((server for server in self.servers if server != current),
                             key=self.servers.get, reverse=True)
        return ordered[:EARLIER_SERVERS]

    def save(self, force=False):
        now = self.clock()
        with self.lock:
            if not self.path or (not force and (not self.dirty or now - self.saved_at < SAVE_EVERY)):
                return
            cutoff = now - KEEP_FOR
            names = {key: entry for key, entry in self.names.items() if entry[-1] >= cutoff}
            servers = {key: seen for key, seen in self.servers.items() if seen >= cutoff}
            if len(names) != len(self.names) or len(servers) != len(self.servers):
                self.dirty = True
            self.names, self.servers = names, servers
            if not self.dirty:
                return
            data = json.dumps({"names": self.names, "servers": self.servers}).encode()
            self.dirty = False
            self.saved_at = now
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self.path, data)
        except OSError:
            with self.lock:
                self.dirty = True  # Try again on the next save.
