"""Remember the names behind tmux's window and session IDs, and find the live window or session that a button pinned
before a tmux restart leads to."""
import time

if __package__:
    from . import targets, tmux
    from .iterm_focus import MissingTarget
else:
    import targets, tmux
    from iterm_focus import MissingTarget


class TmuxRestarts:
    def __init__(self, names):
        self.names = names
        self.windows_read = []
        self.windows_read_at = 0

    def read(self):
        """Read tmux's attached clients by terminal and every window, and remember the windows' names. Raise ValueError
        when no tmux server runs."""
        clients, windows = tmux.read()
        return clients, self.remember(windows)

    def windows(self, fresh_for=0):
        """List every window on the tmux server, or none when no server runs. A list read in the last fresh_for
        seconds is reused."""
        if fresh_for and time.monotonic() - self.windows_read_at < fresh_for:
            return self.windows_read
        try:
            return self.read()[1]
        except ValueError:
            return self.remember([])  # No tmux server runs.

    def remember(self, windows):
        """Keep the session name, window name, and position of each window, and return the windows that have IDs."""
        windows = [window for window in windows
                   if tmux.INSTANCE.fullmatch(window.instance) and tmux.TARGET.fullmatch(window.target)]
        names = {}
        for window in windows:
            names[window.route] = (window.session, window.name, window.index)
            names["session:" + window.session_key] = (window.session,)
        servers = {window.instance for window in windows}
        self.names.remember(names, server=servers.pop() if len(servers) == 1 else None)
        self.windows_read, self.windows_read_at = windows, time.monotonic()
        return windows

    def live_route(self, route, windows):
        """Return the pin route of the live window a tmux button leads to: its own window while that exists,
        otherwise the window with the remembered session name and window name, the remembered position breaking
        a tie. Return None when no window matches."""
        live = {window.route for window in windows}
        if route in live:
            return route
        name = self.names.name(route)
        if not name:
            return None
        session, window_name, index = name
        found = [window for window in windows if window.session == session and window.name == window_name]
        if len(found) > 1:
            found = [window for window in found if window.index == index]
        return found[0].route if len(found) == 1 else None

    def live_session(self, key, windows):
        """Return the live session key for a page's tmux session: its own while that session exists, otherwise the
        session with the remembered name. Keep the key when nothing matches, so the usual notice explains."""
        if key in (None, "auto") or any(window.session_key == key for window in windows):
            return key
        name = self.names.name("session:" + key)
        found = {window.session_key for window in windows if name and window.session == name[0]}
        return found.pop() if len(found) == 1 else key

    def former_routes(self, windows):
        """Return {route: live route} for buttons pinned on recent earlier tmux servers whose window has the same
        names now."""
        current = windows[0].instance if windows else None
        former = {}
        for server in self.names.earlier_servers(current):
            for route in self.names.keys(f"/tmux/{server}/"):
                if (live := self.live_route(route, windows)) and live != route:
                    former[route] = live
        return former

    def follow(self, window, windows):
        """Return the live window a tmux button leads to: its own window while it exists, otherwise the window with
        the remembered names. Raise MissingTarget when no window in windows matches."""
        live = self.live_route(window.route, windows)
        if live:
            return window if live == window.route else targets.parse(live)
        if name := self.names.name(window.route):
            raise MissingTarget(f"No tmux window called “{name[1]}” is open in the session “{name[0]}”.")
        if all(each.instance != window.server for each in windows):
            raise MissingTarget("tmux restarted, so this button’s window is gone.")
        raise MissingTarget("This tmux window has closed.")
