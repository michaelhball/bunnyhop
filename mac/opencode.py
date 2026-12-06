"""OpenCode sessions, read from the background service that OpenCode's app and terminal interface share."""
import base64
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from threading import Lock, Thread

SESSION_ID = re.compile(r"ses_[0-9A-Za-z]{26}")
REGISTRATION = Path.home() / ".local" / "state" / "opencode" / "service.json"
# The terminal interface titles its terminal "OC | <session title>", and "OpenCode" before a session starts.
TERMINAL_TITLE = re.compile(r"OC \| (.+)")
# The OpenCode app titles its window "<session title> · OpenCode" while a session is open.
APP_TITLE = re.compile(r"(.+) · OpenCode")
LIMIT = 500


def endpoint():
    """Return the running service's loopback address and authorization header, or None."""
    try:
        record = json.loads(REGISTRATION.read_text())
        os.kill(int(record["pid"]), 0)
        url, password = record["url"], record["password"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(url, str) or not re.fullmatch(r"http://127\.0\.0\.1:\d{1,5}", url) or not isinstance(password, str):
        return None
    return url, "Basic " + base64.b64encode(f"opencode:{password}".encode()).decode()


def get(service, path):
    url, authorization = service
    request = urllib.request.Request(url + path, headers={"Authorization": authorization})
    with urllib.request.urlopen(request, timeout=2) as reply:
        return json.loads(reply.read())["data"]


def sessions(service):
    """Return top-level sessions across projects, most recently updated first."""
    found = get(service, f"/api/session?parentID=null&order=desc&limit={LIMIT}")
    return [s for s in found if isinstance(s, dict) and isinstance(s.get("id"), str) and SESSION_ID.fullmatch(s["id"])
            and not s.get("parentID")]


def statuses(service):
    """Return busy or waiting for each session whose agent runs now. Every other session is idle."""
    states = {}
    for session in get(service, "/api/session/active"):
        if not SESSION_ID.fullmatch(session):
            continue
        # A permission request or a question leaves the session running while it waits for the user.
        asking = get(service, f"/api/session/{session}/permission") or get(service, f"/api/session/{session}/form")
        states[session] = "waiting" if asking else "busy"
    return states


def recent():
    """Return sessions for the picker: name and project folder, most recent first."""
    service = endpoint()
    if not service:
        return []
    return [{"id": s["id"], "name": s.get("title") or "Untitled session",
             "project": os.path.basename(((s.get("location") or {}).get("directory") or "").rstrip("/"))}
            for s in sessions(service)]


def terminal_title(title):
    """Return the session title in an OpenCode terminal title, "" before a session starts, or None for other titles.

    iTerm shows the program name after the title, as in "OC | Fix login (opencode)".
    """
    title = title.strip()
    if title in ("OpenCode", "OpenCode (opencode)"):
        return ""
    match = TERMINAL_TITLE.fullmatch(title)
    return match[1] if match else None


class OpenCodeActivity:
    """Read session titles and statuses in the background about once a second, so phone polls never wait for the
    OpenCode service."""

    def __init__(self):
        self.lock = Lock()
        self.updating = False
        self.read_at = float("-inf")
        self.states, self.titles = {}, {}

    def _current(self):
        """Start a read when the last one is a second old, and return the latest statuses and titles."""
        with self.lock:
            if not self.updating and time.monotonic() - self.read_at >= 1:
                self.updating = True
                Thread(target=self.refresh, daemon=True).start()
            return self.states, self.titles

    def refresh(self):
        states, titles = {}, {}
        try:
            if service := endpoint():
                found = sessions(service)
                active = statuses(service)
                states = {s["id"]: active.get(s["id"], "idle") for s in found}
                states.update(active)
                for s in reversed(found):  # The most recent session wins a shared title.
                    if s.get("title"):
                        titles[s["title"]] = s["id"]
        except (OSError, ValueError, KeyError, TypeError, urllib.error.URLError):
            states, titles = {}, {}  # A stopped or older OpenCode service shows no status.
        finally:
            with self.lock:
                self.states, self.titles = states, titles
                self.read_at = time.monotonic()
                self.updating = False

    def by_session(self, wanted):
        """Return the status of each requested session, or of every session when wanted is None."""
        states, _ = self._current()
        return {k: v for k, v in states.items() if wanted is None or k in wanted}

    def shown_in_app(self, title):
        """Return the ID of the session an OpenCode app window title names, or None."""
        match = APP_TITLE.fullmatch(title.strip())
        return self._current()[1].get(match[1]) if match else None

    def by_title(self, title):
        """Return the status of the session an OpenCode terminal shows, or None for a terminal running something else."""
        session = terminal_title(title)
        if session is None:
            return None
        states, titles = self._current()
        match = titles.get(session) or titles.get(session.removesuffix(" (opencode)"))
        return states.get(match, "idle")
