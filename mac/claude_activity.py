"""Claude Code activity for local tmux terminals and for the Claude app's Claude Code sessions."""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from threading import Lock, Thread


STATES = {"idle", "busy", "waiting"}
OPTIONS = dict(stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4, text=True)


def agent_sessions():
    """Return Claude Code's top-level interactive sessions, from terminals and from the Claude app."""
    # The menu bar app does not inherit the user's interactive shell PATH.
    search_path = f"{Path.home()}/.local/bin:/opt/homebrew/bin:/usr/local/bin"
    claude = shutil.which("claude", path=search_path)
    if not claude:
        return []
    # This is Claude Code's supported read-only session status interface. Run
    # outside the user's projects. Never forward names, paths or prompts.
    sessions = json.loads(subprocess.check_output(
        [claude, "agents", "--json"], cwd=Path.home(),
        env={**os.environ, "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}, **OPTIONS))
    if not isinstance(sessions, list):
        return []
    return [s for s in sessions if isinstance(s, dict)
            and s.get("kind") == "interactive" and type(s.get("pid")) is int and s["pid"] > 0
            and not s.get("parentSessionId") and not s.get("agentId")
            and isinstance(s.get("status"), str) and s["status"] in STATES]


def session_activity(sessions):
    return {s["sessionId"].lower(): s["status"] for s in sessions if isinstance(s.get("sessionId"), str)}


def terminal_activity(sessions):
    states = {s["pid"]: s["status"] for s in sessions}
    if not states:
        return {}
    processes = subprocess.check_output(
        ["/bin/ps", "-p", ",".join(map(str, states)), "-o", "pid=,ppid=,tty=,pgid=,tpgid=,stat="], **OPTIONS)
    foreground_groups = {}
    for row in processes.splitlines():
        fields = row.split()
        if len(fields) != 6:
            continue
        pid, parent, tty, group, foreground, stat = fields
        if group != foreground or stat.startswith(("T", "Z")) or tty in ("??", "?"):
            continue
        foreground_groups.setdefault(("/dev/" + tty, int(group)), {})[int(pid)] = int(parent)
    terminals = {}
    for (tty, group), members in foreground_groups.items():
        # A child agent can inherit the foreground job's tty and process group.
        # The group leader, or the sole top-level interactive process in a wrapper, owns the prompt.
        roots = [pid for pid, parent in members.items() if parent not in members]
        owner = group if group in members else roots[0] if len(roots) == 1 else None
        if owner in states:
            terminals[tty] = states[owner]
    return terminals


def registry_stamp():
    # Use metadata only as a cheap change hint. The periodic refresh also works
    # with a custom Claude config directory or a different registry layout.
    try:
        with os.scandir(Path.home() / ".claude" / "sessions") as files:
            return sorted((entry.name, entry.stat(follow_symlinks=False).st_mtime_ns) for entry in files
                          if entry.name.endswith(".json") and entry.name[:-5].isdigit())
    except OSError:
        return None


class ClaudeActivity:
    def __init__(self):
        self.lock = Lock()
        self.check_after = self.refresh_by = self.last_read = 0
        self.signature = None
        self.updating = False
        self.panes, self.states, self.sessions, self.terminals = {}, {}, {}, {}

    def snapshot(self, panes):
        """Return cached states by (tmux server, pane ID), without waiting for Claude."""
        with self.lock:
            self.panes = panes
            return self._cached(lambda: self.states) if panes else {}

    def by_session(self):
        """Return cached states by Claude Code session ID, without waiting for Claude."""
        with self.lock:
            return self._cached(lambda: self.sessions)

    def by_terminal(self, ttys):
        """Return cached states by terminal device, such as an iTerm tab's, without waiting for Claude."""
        with self.lock:
            terminals = self._cached(lambda: self.terminals)
            return {tty: terminals[tty] for tty in ttys if tty in terminals}

    def _cached(self, states):
        # Callers hold the lock.
        now = time.monotonic()
        if not self.updating and now >= self.check_after:
            self.check_after = now + 1
            signature = (self.panes, registry_stamp())
            if signature != self.signature or now >= self.refresh_by:
                self.signature = signature
                self.refresh_by = now + (4 if "busy" in self.sessions.values() else 30)
                self.updating = True
                Thread(target=self._refresh, args=(self.panes,), daemon=True).start()
        return states() if now - self.last_read < 40 else {}

    def _refresh(self, panes):
        states, sessions, terminals = {}, {}, {}
        try:
            found = agent_sessions()
            sessions = session_activity(found)
            terminals = terminal_activity(found)
            states = {identity: terminals[tty] for tty, identity in panes.items() if terminals.get(tty)}
        except (OSError, ValueError, subprocess.SubprocessError):
            pass  # An unavailable or older Claude CLI must never interrupt hopping.
        finally:
            with self.lock:
                self.states, self.sessions, self.terminals = states, sessions, terminals
                self.last_read = time.monotonic()
                if "busy" in sessions.values():
                    self.refresh_by = min(self.refresh_by, self.last_read + 4)
                self.updating = False
