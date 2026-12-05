"""Read Codex turn status for desktop chats and terminal sessions without reading any chat content."""
import os
import plistlib
import re
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path
from threading import Lock, Thread

if __package__:
    from . import conversations
else:
    import conversations

# The Codex terminal UI puts its state at the start of the terminal title: a braille spinner frame while
# a turn runs, and a blinking "[ ! ]" or "[ . ]" Action Required marker while it waits for the person.
WORKING_TITLE = re.compile(r"[\u2801-\u28ff] ")
WAITING_TITLE = re.compile(r"\[ [!.] \] Action Required \| ")


def terminal_status(command, title):
    """Return the state of a Codex terminal session in the foreground of a tmux pane."""
    if command != "codex":
        return None
    if WAITING_TITLE.match(title):
        return "waiting"
    return "busy" if WORKING_TITLE.match(title) else "idle"


def watch_ids(headers):
    """Clients normally request just the chat buttons on their visible page."""
    if not headers:
        return frozenset()
    if headers == ["all"]:
        return None
    ids = headers[0].lower().split(",")
    if len(headers) != 1 or len(ids) > 96 or not all(re.fullmatch(conversations.UUID, s, re.ASCII) for s in ids):
        raise ValueError("Invalid Codex chat selection")
    return frozenset(ids)


def elapsed_seconds(value):
    days, _, clock = value.rpartition("-")
    seconds = 0
    for part in clock.split(":"):
        seconds = seconds * 60 + int(part)
    return int(days or 0) * 86400 + seconds


def desktop_workers():
    # comm contains executable paths only. A CLI launched from a terminal can use
    # the very same binary, so verify its desktop app is also its ancestor.
    rows = subprocess.check_output(["/bin/ps", "-axww", "-o", "pid=,ppid=,etime=,comm="],
                                   timeout=2, text=True, errors="replace")
    processes = {}
    for row in rows.splitlines():
        fields = row.split(None, 3)
        if len(fields) == 4:
            pid, parent, elapsed, executable = fields
            processes[int(pid)] = (int(parent), elapsed, executable)
    bundles, workers = {}, {}
    now = time.time()
    for pid, (parent, elapsed, executable) in processes.items():
        bundle, separator, _ = executable.partition(".app/Contents/")
        if not separator or not executable.endswith("/codex"):
            continue
        if bundle not in bundles:
            contents = Path(bundle + ".app") / "Contents"
            try:
                with (contents / "Info.plist").open("rb") as f:
                    info = plistlib.load(f)
                main = info.get("CFBundleExecutable")
                bundles[bundle] = str(contents / "MacOS" / main) if (
                    info.get("CFBundleIdentifier") == "com.openai.codex" and isinstance(main, str)) else None
            except (OSError, ValueError, plistlib.InvalidFileException):
                bundles[bundle] = None
        seen = set()
        while bundles[bundle] and parent in processes and parent not in seen:
            seen.add(parent)
            parent, _, ancestor = processes[parent]
            if ancestor == bundles[bundle]:
                workers[pid] = now - elapsed_seconds(elapsed)
                break
    return workers


def open_turn_files(workers, wanted):
    # lsof's p and n fields identify the worker and file. Never open a rollout.
    result = subprocess.run(["/usr/sbin/lsof", "-nP", "-w", "-a", "-p", ",".join(map(str, workers)), "-Fpn"],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="replace", timeout=2)
    opened = {}
    owner = None
    for line in result.stdout.splitlines():
        if line.startswith("p") and line[1:].isdigit():
            owner = workers.get(int(line[1:]))
        elif owner is not None and line.startswith("n") and line[1:] in wanted:
            path = line[1:]
            opened[path] = min(owner, opened.get(path, owner))
    return opened


def read_activity(wanted):
    workers = desktop_workers()
    if not workers:
        return {}
    root = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve()
    catalog = conversations.latest_database(root, "state")
    history = conversations.latest_database(root, "thread_history")
    if not catalog or not history:
        return {}
    states, running = {}, {}
    with closing(conversations._read_only(catalog)) as catalog_db, closing(conversations._read_only(history)) as turns:
        columns = {row[1] for row in catalog_db.execute("PRAGMA table_info(threads)")}
        query = "SELECT id, rollout_path FROM threads WHERE archived = 0 AND source IN ('cli', 'vscode')"
        if "thread_source" in columns:
            query += " AND (thread_source IS NULL OR thread_source = 'user')"
        if wanted is not None:
            query += " AND id IN (" + ",".join("?" for _ in wanted) + ")"
        for key, path in catalog_db.execute(query, tuple(wanted or ())):
            row = turns.execute("""SELECT status, started_at FROM thread_turns WHERE thread_id = ?
                AND (root_turn_id IS NULL OR root_turn_id = turn_id)
                ORDER BY rollout_ordinal DESC LIMIT 1""", (key,)).fetchone()
            if row is None:
                continue
            status, started = row
            if status in ("completed", "interrupted"):
                states[key] = "idle"
            elif status == "inProgress" and path and isinstance(started, (float, int)):
                running[key] = (path, started / 1000 if started >= 1e12 else started)
    if running:
        opened = open_turn_files(workers, {path for path, _ in running.values()})
        for key, (path, started) in running.items():
            # A reopened chat can hold an unfinished rollout left by an earlier crash.
            if path in opened and started >= opened[path] - 2:
                states[key] = "busy"
    return states


class CodexActivity:
    def __init__(self):
        self.lock = Lock()
        self.updating = False
        self.last_read = float("-inf")
        self.last_ids = frozenset()
        self.states = {}

    def snapshot(self, wanted):
        if wanted == frozenset():
            return {}
        now = time.monotonic()
        with self.lock:
            age = now - self.last_read
            if not self.updating and (age >= 1 or wanted != self.last_ids):
                self.updating = True
                Thread(target=self._refresh, args=(wanted,), daemon=True).start()
            if age > 4:
                return {}
            return self.states if wanted is None else {key: self.states[key] for key in wanted if key in self.states}

    def _refresh(self, wanted):
        states = {}
        try:
            states = read_activity(wanted)
        except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError):
            pass  # Status is optional, including on versions with an unfamiliar schema.
        finally:
            with self.lock:
                self.states, self.last_ids = states, wanted
                self.last_read = time.monotonic()
                self.updating = False
