"""Navigation targets only. Never read conversation bodies or forward prompt text."""
import json
import os
import re
import sqlite3
import time
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from threading import Lock

UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
ROUTES = {
    "codex": ("com.openai.codex", "codex://threads/"),
    "claude": ("com.anthropic.claudefordesktop", "claude://claude.ai/chat/"),
    # The Claude app opens one of its own Claude Code sessions from this link, as its Dock menu does.
    "claude-code": ("com.anthropic.claudefordesktop", "claude://code/continue?session=local_"),
    # The OpenCode app opens a session from the background service it shares with OpenCode in terminals.
    "opencode": ("ai.opencode.desktop", "opencode://session/"),
}
CLAUDE_APP = Path.home() / "Library" / "Application Support" / "Claude"


def chat_target(link):
    for app, pattern in (("codex", r"codex://threads/"), ("claude", r"(?:https|claude)://claude\.ai/chat/")):
        match = re.fullmatch(pattern + "(" + UUID + ")/?", link.strip(), re.ASCII)
        if match:
            return {"app": app, "id": match[1].lower()}
    raise ValueError("Copy the link to an existing Codex or Claude chat on your Mac.")


def _index_names(root, wanted=None):
    names = {}
    try:
        with (root / "session_index.jsonl").open(encoding="utf-8") as rows:
            for row in rows:
                try:
                    item = json.loads(row)
                except ValueError:
                    continue
                if not isinstance(item, dict):
                    continue
                key, title = item.get("id"), item.get("thread_name")
                if isinstance(key, str) and re.fullmatch(UUID, key) and isinstance(title, str) and title.strip():
                    if wanted is None or key in wanted:
                        names[key] = (str(item.get("updated_at", "")), title.strip()[:240])
    except FileNotFoundError:
        pass
    return names


def read_only(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.25)


def codex_home():
    """Return Codex's data folder: CODEX_HOME when set, otherwise ~/.codex."""
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve()


# The chats a person sees in Codex: root chats from the app or the command line, not archived and not started by an agent.
def user_threads(columns):
    """Return the SQL condition on Codex's threads table that keeps only the chats a person sees."""
    human = " AND (thread_source IS NULL OR thread_source = 'user')" if "thread_source" in columns else ""
    return "archived = 0 AND source IN ('cli', 'vscode')" + human


SIDEBAR_KEYS = ("pinned-thread-ids", "pinned-project-ids", "local-projects", "thread-project-assignments",
                "thread-project-membership-host-ids", "sidebar-project-thread-orders",
                "app-server-project-id-by-legacy-project-id-by-host")


def _sidebar(root):
    database = root / ".codex-global-state.sqlite"
    if not database.exists():
        try:
            settings = json.loads((root / ".codex-global-state.json").read_text())
        except FileNotFoundError:
            settings = {}
        return settings, []
    values, orders = {}, []
    with closing(read_only(database)) as db:
        keys = ",".join("?" for _ in SIDEBAR_KEYS)
        rows = db.execute(f"""SELECT scope, key, value FROM settings
            WHERE (scope = 'global' AND key IN ({keys}))
            OR (scope LIKE 'electron-owner-atoms:%' AND key = 'unified-sidebar-pinned-order-v1')""", SIDEBAR_KEYS)
        for scope, key, raw in rows:
            try:
                value = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if scope == "global":
                values[key] = value
            elif isinstance(value, list):
                orders.append(value)
    return values, orders


def _strings(value):
    return [s for s in value if isinstance(s, str)] if isinstance(value, list) else []


def _ordered_chats(rows, index, sidebar, orders, root):
    thread_prefix, project_prefix = "codex:thread:local:", "codex:project:"
    projects = sidebar.get("local-projects", {})
    assignments = sidebar.get("thread-project-assignments", {})
    hosts = sidebar.get("thread-project-membership-host-ids", {})
    mappings = sidebar.get("app-server-project-id-by-legacy-project-id-by-host", {}).get("local:" + str(root), {})
    aliases = {native: legacy for legacy, native in mappings.items() if isinstance(native, str)}
    inside_orders = sidebar.get("sidebar-project-thread-orders", {})
    chats, groups = {}, {}
    direct = _strings(sidebar.get("pinned-thread-ids"))
    for key, name, cwd, flagged, native_project in rows:
        if not isinstance(key, str) or not re.fullmatch(UUID, key) or hosts.get(key, "local") != "local":
            continue
        if flagged and "pinned-thread-ids" not in sidebar:
            direct.append(key)
        assignment = assignments.get(key, {})
        project = aliases.get(native_project, native_project)
        if isinstance(assignment, dict) and assignment.get("projectKind") == "local":
            project = assignment.get("projectId") or project
        details = projects.get(project, {})
        label = details.get("name") or (Path(cwd).name if cwd else "")
        name = name or index.get(key, ("", ""))[1] or "Untitled chat"
        chats[key] = {"id": key, "name": name[:240], "project": label[:128], "pinned": False}
        if project:
            groups.setdefault(project, []).append(key)

    pinned_projects = _strings(sidebar.get("pinned-project-ids"))
    roots = [thread_prefix + key for key in direct] + [project_prefix + key for key in pinned_projects]
    # Some desktop versions retain an earlier mixed order after a pin moves to a project.
    # An order must describe the current local pins before it may override their separate lists.
    local = set(roots)
    for order in orders:
        items = [s for s in _strings(order) if s.startswith((thread_prefix, project_prefix))]
        if len(items) == len(local) and set(items) == local:
            roots = items
            break
    direct_set = set(direct)
    result = []
    for entry in roots:
        if entry.startswith(thread_prefix):
            key = entry[len(thread_prefix):]
            if key in chats:
                chat = chats.pop(key)
                chat["pinned"] = True
                result.append(chat)
        else:
            project = entry[len(project_prefix):]
            custom = _strings(inside_orders.get(project, inside_orders.get(entry)))
            rank = {key.removeprefix(thread_prefix): i for i, key in enumerate(custom)}
            for key in sorted(groups.get(project, []), key=lambda k: rank.get(k, len(rank))):
                if key in chats and key not in direct_set:
                    chat = chats.pop(key)
                    chat["pinnedProjectID"] = project
                    result.append(chat)
    return (result + list(chats.values()))[:2000]



def latest_database(root, prefix):
    matches = [(int(m[1]), path) for path in root.glob(prefix + "_*.sqlite")
               if (m := re.fullmatch(re.escape(prefix) + r"_([0-9]+)\.sqlite", path.name))]
    return max(matches)[1] if matches else None


@lru_cache(maxsize=1)
def _focus_titles(root, index_version):
    titles = {}
    for key, (_, title) in _index_names(root).items():
        titles.setdefault(title, set()).add(key.lower())
    return titles


def focused_codex_chat(title):
    """Match window metadata only. Unrelated chats can share the same title."""
    if not title or len(title) >= 240:
        return None
    root = codex_home()
    try:
        index = (root / "session_index.jsonl").stat()
        matches = _focus_titles(root, (index.st_ino, index.st_mtime_ns, index.st_size)).get(title, set())
        if len(matches) <= 1:
            return next(iter(matches), None)
        database = latest_database(root, "state")
        if not database or len(matches) > 128:
            return None
        # Attached agents can inherit the root chat's title. Require every
        # matching ID to resolve to the same explicitly named root.
        roots = set()
        with closing(read_only(database)) as db:
            for current in matches:
                visited = set()
                while current not in visited and len(visited) < 32:
                    visited.add(current)
                    row = db.execute("SELECT attached_thread_parent_id FROM threads WHERE id=?", (current,)).fetchone()
                    if not row:
                        return None
                    if row[0] is None:
                        roots.add(current)
                        break
                    current = row[0]
                else:
                    return None
                if len(roots) > 1:
                    return None
        return next(iter(roots & matches), None)
    except (OSError, ValueError, sqlite3.Error):
        return None


def recent_codex():
    root = codex_home()
    database = latest_database(root, "state")
    try:
        sidebar, orders = _sidebar(root)
        if database:
            with closing(read_only(database)) as db:
                columns = {row[1] for row in db.execute("PRAGMA table_info(threads)")}
                recency = next((key for key in ("recency_at_ms", "updated_at_ms", "updated_at") if key in columns), "0")
                name = "name" if "name" in columns else "NULL"
                flagged = "is_pinned" if "is_pinned" in columns else "0"
                project = "project_id" if "project_id" in columns else "NULL"
                # Only display metadata for root interactive chats. No rollout files or message columns.
                rows = db.execute(f"""SELECT id, {name}, cwd, {flagged}, {project} FROM threads
                    WHERE {user_threads(columns)} ORDER BY {recency} DESC, id""").fetchall()
            missing = {key for key, name, _, _, _ in rows if not name}
            index = _index_names(root, missing) if missing else {}
        else:
            index = _index_names(root)
            rows = [(key, title, "", False, None) for key, (_, title) in
                    sorted(index.items(), key=lambda entry: entry[1][0], reverse=True)
                    if title.casefold() != "guardian review"]
    except (OSError, ValueError, sqlite3.Error) as error:
        raise ValueError("Codex chat metadata is unavailable. Reopen Codex and refresh the list.") from error
    return _ordered_chats(rows, index, sidebar, orders, root)


@lru_cache(maxsize=4096)
def _claude_code_record(path, stamp):
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def _claude_code_records(account=None):
    """Yield (ID, record) for the Claude app's local Claude Code sessions. The records hold titles,
    folders and IDs. The transcripts live elsewhere and are never opened."""
    root = CLAUDE_APP / "claude-code-sessions"
    folders = [root / account] if account and (root / account).is_dir() else [root]
    for folder in folders:
        for path in folder.glob("**/local_*.json"):
            match = re.fullmatch("local_(" + UUID + r")\.json", path.name, re.ASCII)
            try:
                info = path.stat()
            except OSError:
                continue
            record = match and _claude_code_record(path, (info.st_mtime_ns, info.st_size))
            if record and record.get("isArchived") is not True:
                yield match[1].lower(), record


def recent_claude_code():
    """List the Claude app's Claude Code sessions in the order of its default sidebar: latest activity first."""
    try:
        account = json.loads((CLAUDE_APP / "config.json").read_text()).get("lastKnownAccountUuid")
    except (OSError, ValueError, AttributeError):
        account = None
    rows = []
    for key, record in _claude_code_records(account if isinstance(account, str) else None):
        title, folder, activity = record.get("title"), record.get("originCwd") or record.get("cwd"), record.get("lastActivityAt")
        rows.append((activity if type(activity) in (int, float) else 0, key, {
            "id": key, "name": title.strip()[:240] if isinstance(title, str) and title.strip() else "Untitled session",
            "project": Path(folder).name[:128] if isinstance(folder, str) else ""}))
    rows.sort(key=lambda row: (-row[0], row[1]))
    return [session for _, _, session in rows[:2000]]


class _SessionEngines:
    """Map each Claude app session to the Claude Code process session that runs it, reading the app's session
    records at most once a second. Phones ask several times a second, and the records change only when a session
    opens or closes."""

    def __init__(self):
        self.lock = Lock()
        self.root, self.read_at, self.engines = None, float("-inf"), {}

    def get(self):
        with self.lock:
            now = time.monotonic()
            if self.root != CLAUDE_APP or now - self.read_at >= 1:
                self.engines = {key: record["cliSessionId"].lower() for key, record in _claude_code_records()
                                if isinstance(record.get("cliSessionId"), str)}
                self.root, self.read_at = CLAUDE_APP, now
            return self.engines


_session_engines = _SessionEngines()


def claude_code_activity(wanted, states):
    """Map Claude app session IDs to the status of the Claude Code process that runs each session.
    The app starts that process when a session opens, and it reports to Claude Code's session list."""
    if not states:
        return {}  # No Claude Code process runs, so no session can have a status.
    return {key: status for key, engine in _session_engines.get().items()
            if (wanted is None or key in wanted) and (status := states.get(engine))}
