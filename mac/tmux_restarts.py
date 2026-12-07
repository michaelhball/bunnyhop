"""Remember the names behind tmux's window and session IDs, and find the live window or session that a button pinned
before a tmux restart leads to."""
import time

if __package__:
    from . import tmux
    from .iterm_focus import MissingTarget
else:
    import tmux
    from iterm_focus import MissingTarget


class TmuxRestarts:
    def __init__(self, names):
        self.names = names
        self.windows_read = []
        self.windows_read_at = 0

    def windows(self, fresh_for=0):
        """List every window on the tmux server, or none when no server runs. A list read in the last fresh_for
        seconds is reused."""
        if fresh_for and time.monotonic() - self.windows_read_at < fresh_for:
            return self.windows_read
        return self.remember(tmux.live_windows())

    def remember(self, windows):
        """Keep the session name, window name, and position of each window, and return the windows that have IDs."""
        windows = [window for window in windows
                   if tmux.INSTANCE.fullmatch(window.instance) and tmux.TARGET.fullmatch(window.target)]
        names = {}
        for window in windows:
            names["window:" + window.route[len("/tmux/"):]] = (window.session, window.name, window.index)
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
        name = self.names.name("window:" + route[len("/tmux/"):])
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
            for key in self.names.keys(f"window:{server}/"):
                route = "/tmux/" + key[len("window:"):]
                if (live := self.live_route(route, windows)) and live != route:
                    former[route] = live
        return former

    def follow(self, path, session):
        """Replace the window in a tmux button's path and the page's session key with the live ones that have the
        remembered names. Raise MissingTarget when no window has the button's names."""
        pinned = tmux.PINNED_WINDOW.fullmatch(path) or tmux.PINNED_RENAME.fullmatch(path)
        if pinned or session not in (None, "auto"):
            windows = self.windows()
            if pinned:
                route = f"/tmux/{pinned[1]}/{pinned[2]}"
                live = self.live_route(route, windows)
                if live and live != route:
                    path = live + path[len(route):]
                elif not live and (name := self.names.name("window:" + route[len("/tmux/"):])):
                    raise MissingTarget(f"No tmux window called “{name[1]}” is open in the session “{name[0]}”.")
            session = self.live_session(session, windows)
        return path, session
