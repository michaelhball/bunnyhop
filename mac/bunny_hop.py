#!/usr/bin/env python3
"""Local Mac bridge for the bunnyhop Android remote."""
import hmac
import json
import plistlib
import re
import shlex
import subprocess
import time
import unicodedata
from pathlib import Path
from threading import Lock, Thread
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import NamedTuple

if __package__:
    from . import claude_activity, codex_activity, conversations, opencode, slack_targets, terminal_activity
    from .dictation import Dictation
    from .iterm_focus import ItermFocus, MissingTarget, ScriptWorker, SessionStatus
    from .target_names import TargetNames
else:
    import claude_activity, codex_activity, conversations, opencode, slack_targets, terminal_activity
    from dictation import Dictation
    from iterm_focus import ItermFocus, MissingTarget, ScriptWorker, SessionStatus
    from target_names import TargetNames

TARGET = re.compile(r"\$[0-9]+:@[0-9]+")
RENAME = re.compile(r"/window/(" + TARGET.pattern + r")/rename")
TMUX_SERVER = "#{pid}-#{start_time}"
INSTANCE = re.compile(r"[0-9]+-[0-9]+")
SESSION_KEY = re.compile(r"(" + INSTANCE.pattern + r")/(\$[0-9]+)")
PINNED_WINDOW = re.compile(r"/tmux/(" + INSTANCE.pattern + ")/(" + TARGET.pattern + ")")
PINNED_RENAME = re.compile(PINNED_WINDOW.pattern + "/rename")
ITERM_SCRIPT = str(Path(__file__).with_name("iterm.js"))
# A browser tab or window button: its kind, the browser process it was pinned in, and the tab or window.
BROWSER_ITEM = re.compile(r"(tab|browser)_([0-9]+_[0-9.]+)_([0-9A-Za-z.-]+)")
SESSION_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
APPS = {"slack": "com.tinyspeck.slackmacgap", "codex": "com.openai.codex"}
CLIENT_IDENTITY = "#{client_pid}/#{client_created}"
CLIENT_FORMAT = "#{client_tty}\t#{session_id}:#{window_id}\t" + CLIENT_IDENTITY + "\t" + TMUX_SERVER
WINDOW_FORMAT = "#{session_id}:#{window_id}\t#{session_name}\t#{window_index}\t#{window_name}\t#{pane_current_command}"
ACTIVE_TERMINAL = "#{pane_id}=#{pane_tty}"


def companion_version():
    """Return the version in the companion's Info.plist: in mac/app beside this file, or in the app's Contents."""
    here = Path(__file__).resolve().parent
    for plist in (here / "app/Info.plist", here.parent.parent / "Info.plist"):
        if plist.is_file():
            with plist.open("rb") as file:
                return plistlib.load(file).get("CFBundleShortVersionString", "")
    return ""


MAC_VERSION = companion_version()


def run(*args):
    try:
        proc = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=4)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(str(exc)) from exc
    if proc.returncode:
        raise ValueError(proc.stderr.strip() or "Command failed")
    return proc.stdout.rstrip("\n")


def superwhisper_record(verb=None):
    url = "superwhisper://record" + ("/" + verb if verb else "")
    run("/usr/bin/open", "-g", "-b", "com.superduper.superwhisper", url)


def window_name(value):
    # tmux vis-escapes a literal backslash and a dollar before a variable name.
    return re.sub(r"\\\$(?=[a-zA-Z_{])", "$", value.replace("\\\\", "\\"))


def opencode_ids(headers):
    """Read the OpenCode session buttons a phone shows. OpenCode session IDs are case-sensitive."""
    if not headers:
        return frozenset()
    if headers == ["all"]:
        return None
    ids = headers[0].split(",")
    if len(headers) != 1 or len(ids) > 96 or not all(opencode.SESSION_ID.fullmatch(s) for s in ids):
        raise ValueError("Invalid OpenCode session selection")
    return frozenset(ids)


class ChooseTmuxClient(ValueError):
    pass


class TmuxClient(NamedTuple):
    target: str
    identity: str
    instance: str = ""
    session_name: str = ""

    @property
    def session_id(self):
        return self.target.partition(":")[0]

    @property
    def session_key(self):
        return f"{self.instance}/{self.session_id}"


class LiveWindow(NamedTuple):
    instance: str
    target: str
    index: str
    session: str
    name: str

    @property
    def route(self):
        return f"/tmux/{self.instance}/{self.target}"

    @property
    def session_key(self):
        return f"{self.instance}/{self.target.partition(':')[0]}"


class Deck:
    def __init__(self, client, terminal, browser, names=None):
        self.client = client
        self.terminal = terminal
        self.browser = browser
        # Names behind tmux and iTerm IDs, so buttons pinned before a restart find the same-named targets.
        self.names = names or TargetNames()
        self.live_windows = []
        self.live_windows_at = 0
        self.action_lock = Lock()
        self.tabs = None
        self.tabs_read_at = 0
        self.reading_tabs = Lock()
        self.focus = ItermFocus(ITERM_SCRIPT)
        self.session_status = SessionStatus(ITERM_SCRIPT)
        self.mac_apps = ScriptWorker(Path(__file__).with_name("mac_apps.js"))
        self.focus_observer = ScriptWorker(Path(__file__).with_name("mac_apps.js"))
        self.claude = claude_activity.ClaudeActivity()
        self.codex = codex_activity.CodexActivity()
        self.programs = terminal_activity.TerminalActivity()
        self.opencode = opencode.OpenCodeActivity()
        self.dictation = Dictation(
            superwhisper_record,
            lambda op: self.mac_apps.call({"op": op}),
        )

    def clients(self, expected_server=None, *, target=None, include_session_name=False):
        fmt = CLIENT_FORMAT + ("\t#{client_session}" if include_session_name else "")
        args = ["list-clients", "-F", fmt]
        if target:
            # tmux may resolve a missing window to the session's active window.
            # Compare the resolved IDs before we bring any Mac window forward.
            args = ["display-message", "-p", "-t", target, "#{session_id}:#{window_id}", ";", *args]
        if expected_server:
            args = ["display-message", "-p", TMUX_SERVER, ";", *args]
        # tmux separates records with LF. Other Unicode line separators may be
        # part of a name and must not break its association with the client tty.
        rows = run("tmux", *args).split("\n")
        if expected_server and (not rows or rows.pop(0) != expected_server):
            raise MissingTarget("tmux restarted, so this button’s window is gone.")
        if target and (not rows or rows.pop(0) != target):
            raise MissingTarget("This tmux window has closed.")
        return self.parse_clients(rows)

    @staticmethod
    def parse_clients(rows):
        clients = {}
        for row in rows:
            if row:
                tty, target, identity, *metadata = row.split("\t", 4)
                clients[tty] = TmuxClient(target, identity, *metadata)
        return clients

    def choose_client(self, clients):
        if self.client in clients:
            return self.client
        if not self.client and len(clients) == 1:
            return next(iter(clients))
        if not clients:
            raise ValueError("Attach a tmux client on the Mac.")
        raise ChooseTmuxClient("Multiple tmux clients are attached.")

    def tmux_windows(self, fresh_for=0):
        """List every window on the tmux server, or none when no server runs. A list read in the last fresh_for
        seconds is reused."""
        if fresh_for and time.monotonic() - self.live_windows_at < fresh_for:
            return self.live_windows
        fields = (TMUX_SERVER, "#{session_id}:#{window_id}", "#{window_index}", "#{session_name}", "#{window_name}")
        try:
            rows = run("tmux", "list-windows", "-a", "-F", "\t".join(fields)).split("\n")
        except ValueError:
            rows = []
        return self.remember_windows([LiveWindow(*parts) for row in rows if len(parts := row.split("\t", 4)) == 5])

    def remember_windows(self, windows):
        windows = [window for window in windows if INSTANCE.fullmatch(window.instance) and TARGET.fullmatch(window.target)]
        names = {}
        for window in windows:
            names["window:" + window.route[len("/tmux/"):]] = (window.session, window.name, window.index)
            names["session:" + window.session_key] = (window.session,)
        servers = {window.instance for window in windows}
        self.names.remember(names, server=servers.pop() if len(servers) == 1 else None)
        self.live_windows, self.live_windows_at = windows, time.monotonic()
        return windows

    def current_route(self, route, windows):
        """Return the pin route of the live window a tmux button leads to: its own window while that exists,
        otherwise the window with the remembered session name and window name, the remembered position breaking
        a tie. Return None when no window matches."""
        live = {window.route for window in windows}
        if route in live:
            return route
        name = self.names.name("window:" + route[len("/tmux/"):])
        if not name:
            return None
        session, window_name_, index = name
        found = [window for window in windows if window.session == session and window.name == window_name_]
        if len(found) > 1:
            found = [window for window in found if window.index == index]
        return found[0].route if len(found) == 1 else None

    def current_session(self, key, windows):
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
                if (live := self.current_route(route, windows)) and live != route:
                    former[route] = live
        return former

    def follow_restart(self, path, source, session):
        """Replace tmux and iTerm IDs from before a restart with the IDs of the same-named live targets."""
        pinned = PINNED_WINDOW.fullmatch(path) or PINNED_RENAME.fullmatch(path)
        if pinned or session not in (None, "auto"):
            windows = self.tmux_windows()
            if pinned:
                route = f"/tmux/{pinned[1]}/{pinned[2]}"
                live = self.current_route(route, windows)
                if live and live != route:
                    path = live + path[len(route):]
                elif not live and (name := self.names.name("window:" + route[len("/tmux/"):])):
                    raise MissingTarget(f"No tmux window called “{name[1]}” is open in the session “{name[0]}”.")
            session = self.current_session(session, windows)
        return path, self.current_tab(source), session

    def discover_tabs(self, clients=None):
        rows = json.loads(run("osascript", "-l", "JavaScript", ITERM_SCRIPT))
        if clients is None:
            try:
                clients = self.clients(include_session_name=True)
            except ValueError:
                clients = {}
        named = clients
        if any(not client.session_name for client in clients.values()):
            try:
                # Passed-in clients may lack session names, which identify a tab that shows tmux after a restart.
                named = self.clients(include_session_name=True)
            except ValueError:
                named = {}
        items, names = [], {}
        for tab in rows:
            client = clients.get(tab["tty"])
            tab["client"] = client.identity if client else None
            item = {"id": tab["id"], "name": tab["name"], "location": tab["location"], "tmux": client is not None}
            if client and client.session_name:
                item["sessionName"] = client.session_name
            if client and SESSION_KEY.fullmatch(client.session_key):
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
        self.tabs_read_at = time.monotonic()
        return {"tabs": items}

    def current_tab(self, tab_id, discover=True):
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
            if attempt or not discover or time.monotonic() - self.tabs_read_at < 15 or self.reading_tabs.locked():
                return tab_id
            try:
                with self.reading_tabs:
                    self.discover_tabs()
            except (OSError, ValueError, subprocess.SubprocessError):
                return tab_id
        return tab_id

    def former_tabs(self, tab_id):
        """Return the uppercase IDs of tabs remembered from before a restart that lead to this live tab now."""
        tab = (self.tabs or {}).get(tab_id)
        if not tab or "tabName" not in tab:
            return []
        live = {key.lower() for key in self.tabs}
        return [key[len("tab:"):].upper() for key, name in self.names.keys("tab:").items()
                if name == tab["tabName"] and key[len("tab:"):] not in live]

    def source_tab(self, source, clients):
        if self.tabs is None:
            self.discover_tabs(clients)
        tab = self.tabs.get(source)
        client = clients.get(tab["tty"]) if tab else None
        if client is None or client.identity != tab["client"]:
            raise ChooseTmuxClient("The chosen tmux client is no longer attached.")
        return tab

    def session_client(self, clients, session, source):
        attached = {tty: client for tty, client in clients.items()
                    if SESSION_KEY.fullmatch(client.session_key) and (session == "auto" or client.session_key == session)}
        if not attached:
            raise ChooseTmuxClient("Attach a client to this tmux session, or choose another session.")
        if len(attached) == 1:
            return next(iter(attached))
        if source:
            if self.tabs is None:
                self.discover_tabs(clients)
            tab = self.tabs.get(source)
            client = attached.get(tab["tty"]) if tab else None
            if client and client.identity == tab["client"]:
                return tab["tty"]
        raise ChooseTmuxClient("Multiple tmux clients are attached. Choose the iTerm tab for this session.")

    def iterm_source(self, tty, clients):
        identity = clients[tty].identity
        def match():
            return next((tab["id"] for tab in (self.tabs or {}).values()
                         if tab["tty"] == tty and tab["client"] == identity), None)

        source = match()
        if not source:
            self.discover_tabs(clients)
            source = match()
        if not source:
            raise ValueError("No matching iTerm tab. Choose the tab running this tmux session.")
        return source

    def focus_tab(self, source):
        if not SESSION_ID.fullmatch(source):
            raise ValueError("Invalid iTerm session")
        source = self.current_tab(source)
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

    def foreground(self, details):
        try:
            focus = self.focus_observer.call({"op": "currentFocus", "details": details}, timeout=1)
        except ValueError:
            return [], None
        routes = self.with_former_browser_routes(focus.get("routes", []), focus)
        if instance := focus.get("axOwner"):
            try:
                window = self.mac_apps.try_call({"op": "focusedAXWindow", "instance": instance})
                if window and window.get("route"):
                    routes.insert(max(0, len(routes) - 1), window["route"])
            except ValueError:
                pass
        chat = focus.get("chat")
        if not chat and focus.get("codexTitle"):
            chat = ("codex", conversations.focused_codex_chat(focus["codexTitle"]))
        if not chat and isinstance(focus.get("openCodeTitle"), str):
            chat = ("opencode", self.opencode.shown_in_app(focus["openCodeTitle"]))
        if chat and chat[0] == "opencode" and chat[1] and opencode.SESSION_ID.fullmatch(chat[1]):
            routes.insert(0, f"/chat/opencode/{chat[1]}")
        elif chat and chat[0] in conversations.ROUTES and chat[1] and SESSION_ID.fullmatch(chat[1]):
            routes.insert(0, f"/chat/{chat[0]}/{chat[1].lower()}")
        return routes, focus.get("tty")

    @staticmethod
    def add_focused_tmux(routes, client):
        if client and INSTANCE.fullmatch(client.instance) and TARGET.fullmatch(client.target):
            routes.insert(0, f"/tmux/{client.instance}/{client.target}")

    def claude_code_activity(self, wanted):
        return conversations.claude_code_activity(wanted, self.claude.by_session())

    def focus_routes(self, details):
        routes, tty = self.foreground(details)
        if tty and "tmux" in details:
            try:
                self.add_focused_tmux(routes, self.clients().get(tty))
            except ValueError:
                pass  # iTerm may be in front without an attached tmux server.
        return self.with_former_routes(routes, self.tmux_windows(fresh_for=5) if self.names.keys("window:") else [])

    def state(self, source=None, session=None, focus=None):
        response = {"windows": [], "notice": "", "dictationControl": True}
        tty_in_focus = None
        if focus is not None:
            response["focusRoutes"], tty_in_focus = self.foreground(focus)
        if session is not None:
            response["pinWindows"] = []
        live = []
        try:
            # tmux executes both queries with a single connection to its server.
            rows = run("tmux", "list-clients", "-F", "client\t" + CLIENT_FORMAT, ";",
                       "list-windows", "-a", "-F", "\t".join(("window", WINDOW_FORMAT, TMUX_SERVER,
                                                                ACTIVE_TERMINAL, "#{pane_title}"))).split("\n")
            live = self.remember_windows([LiveWindow(fields[5], fields[0], fields[2], fields[1], fields[3])
                                          for row in rows if row.startswith("window\t")
                                          and len(fields := row[7:].split("\t", 7)) >= 7])
            # A page's tmux session and tab may date from before a restart. The page learns the ones that show it now.
            requested = source
            session, source = self.current_session(session, live), self.current_tab(source)
            if source and source != requested:
                response["sourceTab"] = source
            clients = self.parse_clients(row[7:] for row in rows if row.startswith("client\t"))
            if tty_in_focus:
                self.add_focused_tmux(response["focusRoutes"], clients.get(tty_in_focus))
            if session is None:  # Older phones expect all windows when no source was set.
                tty = self.source_tab(source, clients)["tty"] if source else self.choose_client(clients)
                selected = clients[tty]
                response["windows"] = self.read_windows(rows, selected.target, {selected.session_id} if source else None)
            else:
                selected = None
                try:
                    selected = clients[self.session_client(clients, session, source)]
                except ValueError as exc:
                    response.update(notice=str(exc), needsTmuxClient=True)
                sessions = {c.session_id for c in clients.values() if SESSION_KEY.fullmatch(c.session_key)}
                windows = self.read_windows(rows, selected.target if selected else None, sessions)
                response["pinWindows"] = [{k: w[k] for k in ("pinRoute", "name", "claudeStatus", "agentStatus", "agent",
                                                                     "program")
                                           if k in w}
                                          for w in windows if "pinRoute" in w]
                # Buttons pinned before a tmux restart show the window that has their names now.
                pins = {pin["pinRoute"]: pin for pin in response["pinWindows"]}
                response["pinWindows"] += [{**pins[now], "pinRoute": route}
                                           for route, now in self.former_routes(live).items() if now in pins]
                if selected:
                    response["sessionKey"] = selected.session_key
                    response["windows"] = [w for w in windows if w["target"].partition(":")[0] == selected.session_id]
        except ChooseTmuxClient as exc:
            response.update(notice=str(exc), needsTmuxClient=True)
        except ValueError as exc:
            response["notice"] = str(exc)
            if session is not None:
                response["needsTmuxClient"] = True
        if "focusRoutes" in response:
            response["focusRoutes"] = self.with_former_routes(response["focusRoutes"], live)
        return response

    def with_former_routes(self, routes, windows):
        """Follow each focused route with the routes of buttons pinned before a restart that lead to it now, so
        those buttons get the outline too."""
        former = {}
        if any(route.startswith("/tmux/") for route in routes):
            for route, now in self.former_routes(windows).items():
                former.setdefault(now, []).append(route)
        result = []
        for route in routes:
            result.append(route)
            result += former.get(route, [])
            if route.startswith("/tab/"):
                result += ["/tab/" + tab for tab in self.former_tabs(route[len("/tab/"):])]
        return result

    def read_windows(self, rows, active, sessions):
        windows, terminals, window_panes, window_ttys, codex, openers = [], {}, {}, {}, {}, {}
        for row in rows:
            if not row.startswith("window\t"):
                continue
            # The active pane's title comes last because a program can put a tab in it.
            fields = row[7:].split("\t", 7)
            if len(fields) == 7:
                fields.append("")
            if len(fields) != 8:
                continue
            target, session, index, name, command, instance, terminal, title = fields
            if sessions is not None and target.partition(":")[0] not in sessions:
                continue
            item = dict(target=target, name=window_name(name), detail=f"{session}  ·  window {index}  ·  {command}",
                        active=target == active)
            if INSTANCE.fullmatch(instance):
                item["pinRoute"] = f"/tmux/{instance}/{target}"
                pane, _, tty = terminal.partition("=")
                if pane.startswith("%") and tty.startswith("/dev/"):
                    identity = (instance, pane)
                    terminals[tty] = identity
                    window_panes[target] = identity
                    window_ttys[target] = tty
            if status := codex_activity.terminal_status(command, title):
                codex[target] = status
            elif command == "opencode" or opencode.TERMINAL_TITLE.fullmatch(title):
                openers[target] = self.opencode.by_title(title) or "idle"
            windows.append(item)
        activity = self.claude.snapshot(terminals)
        programs = self.programs.snapshot(window_ttys.values())
        for item in windows:
            # Phones that predate the agent field read Claude Code's status from claudeStatus.
            if status := activity.get(window_panes.get(item["target"])):
                item.update(claudeStatus=status, agentStatus=status, agent="claude")
            elif status := codex.get(item["target"]):
                item.update(agentStatus=status, agent="codex")
            elif status := openers.get(item["target"]):
                item.update(agentStatus=status, agent="opencode")
            elif (program := programs.get(window_ttys.get(item["target"]))) and program not in terminal_activity.OWN_STATUS:
                item.update(agentStatus="busy", agent="program", program=program)
        return windows

    def tab_activity(self, ids):
        """Return the status of each requested iTerm tab, by lowercase tab ID: the coding agent's status, or busy
        while another program runs."""
        tabs = {key.lower(): tab for key, tab in (self.tabs or {}).items()}
        sessions = {key.lower(): key for key in self.tabs or {}}
        # A tab button pinned before a restart reports the tab that has its tmux session or title now.
        current = {i: self.current_tab(i, discover=False).lower() for i in ids}
        now = time.monotonic()
        stale = now - self.tabs_read_at > (15 if any(i not in tabs for i in current.values()) else 60)
        if stale and not self.reading_tabs.locked():
            # Reading iTerm takes a moment, so pinned tabs learn their terminals in the background.
            self.tabs_read_at = now
            Thread(target=self.read_tabs, daemon=True).start()
        ttys = {tabs[i]["tty"]: i for i in set(current.values()) if i in tabs}
        claude = self.claude.by_terminal(ttys)
        programs = self.programs.snapshot(ttys)
        # Claude Code and Codex report their status to iTerm. iTerm keeps a status after the agent quits, so it
        # counts only while the agent runs in front.
        agents = {tty for tty, program in programs.items() if program in ("claude", "codex")}
        reported = self.session_status.snapshot({sessions[ttys[tty]]: (tabs[ttys[tty]].get("windowId"),
                                                                      tabs[ttys[tty]].get("tabIndex"))
                                                 for tty in agents})
        activity = {}
        for tty, key in ttys.items():
            program, session = programs.get(tty), sessions[key]
            if tty in agents and session in reported:
                activity[key] = {"status": reported[session], "agent": program}
            elif tty in claude:
                activity[key] = {"status": claude[tty], "agent": "claude"}
            elif program == "opencode":
                # OpenCode names its session in the terminal title, which iTerm reports as the tab's name.
                activity[key] = {"status": self.opencode.by_title(tabs[key].get("name", "")) or "idle",
                                 "agent": "opencode"}
            elif program and program not in terminal_activity.OWN_STATUS:
                activity[key] = {"status": "busy", "agent": "program", "program": program}
        return {requested: activity[live] for requested, live in current.items() if live in activity}

    def read_tabs(self):
        with self.reading_tabs:
            try:
                self.discover_tabs()
            except (OSError, ValueError, subprocess.SubprocessError):
                pass  # iTerm is closed or slow. Tab buttons show no status until the next read.

    def activate(self, key):
        if key in APPS:
            self.mac_target("/apps/" + APPS[key])
            return
        if key == "browser" and not self.browser:
            script = """ObjC.import('AppKit');
            var url = $.NSURL.URLWithString('https://example.com');
            ObjC.unwrap($.NSBundle.bundleWithURL($.NSWorkspace.sharedWorkspace.URLForApplicationToOpenURL(url)).bundleIdentifier)"""
            bundle = run("osascript", "-l", "JavaScript", "-e", script)
            return self.mac_target("/apps/" + bundle)
        name = {"terminal": self.terminal, "browser": self.browser}.get(key)
        if not name:
            raise ValueError("Unknown application")
        self.mac_apps.call({"op": "focus", "name": name})

    def mac_target(self, path, listing=False):
        parts = path.split("/")
        if parts == ["", "apps"] and listing:
            return self.mac_apps.call({"op": "apps"})
        if len(parts) not in (3, 4) or parts[:2] != ["", "apps"]:
            raise ValueError("Invalid app destination")
        if not all(re.fullmatch(r"[a-zA-Z0-9._-]{1,255}", key) for key in parts[2:]):
            raise ValueError("Invalid app destination")
        if listing and parts[3:] == ["tabs"]:
            return self.remember_browser(parts[2], self.mac_apps.call({"op": "browserTabs", "app": parts[2]}, timeout=45))
        if listing and len(parts) != 3:
            raise ValueError("Invalid window list")
        if listing:
            return self.remember_browser(parts[2], self.mac_apps.call({"op": "windows", "app": parts[2], "window": None},
                                                                      timeout=45))
        request = {"op": "focus", "app": parts[2], "window": parts[3] if len(parts) == 4 else None}
        if len(parts) == 4 and (remembered := self.remembered_browser(parts[2], parts[3])):
            request["remembered"] = remembered
        return self.mac_apps.call(request, timeout=4)

    def remember_browser(self, app, result):
        """Keep each listed browser tab's address and position, each browser window's given name and tab
        addresses, and each other window's title, so their buttons find them again after the app restarts.
        Phones get the list without the addresses and given names."""
        names = {}
        for item in result.get("items", []):
            key = f"app:{app}/{item.get('id', '')}"
            if "address" in item:
                names[key] = ("tab", item.pop("address"), str(item.pop("position", 0)))
            elif "addresses" in item:
                names[key] = ("window", item.pop("given", ""), *item.pop("addresses")[:50])
            elif str(item.get("id", "")).startswith("ax_") and item.get("name"):
                names[key] = ("titled", item["name"])
        self.names.remember(names)
        return result

    def remembered_browser(self, app, item):
        parts = self.names.name(f"app:{app}/{item}")
        if parts and parts[0] == "tab" and len(parts) == 3:
            return {"kind": "tab", "address": parts[1], "position": int(parts[2] or 0)}
        if parts and parts[0] == "window":
            return {"kind": "window", "given": parts[1], "addresses": list(parts[2:])}
        if parts and parts[0] == "titled" and len(parts) == 2:
            return {"kind": "titled", "title": parts[1]}
        return None

    def with_former_browser_routes(self, routes, focus):
        """Follow the front browser tab and window with the routes of buttons from before the browser restarted
        that lead to them now: a tab at the same address, or a window with the same given name. A front tab that
        navigated keeps its remembered address current."""
        address, given = focus.get("frontAddress"), focus.get("frontGiven")
        result = []
        for route in routes:
            result.append(route)
            parts = route.split("/")
            live = BROWSER_ITEM.fullmatch(parts[3]) if len(parts) == 4 and parts[1] == "apps" else None
            if not live:
                continue
            prefix = f"app:{parts[2]}/{live[1]}_"
            key = f"app:{parts[2]}/{parts[3]}"
            if live[1] == "tab" and address:
                if (known := self.names.name(key)) and known[0] == "tab" and known[1] != address:
                    self.names.remember({key: ("tab", address, known[2])})
                wanted = ("tab", address)
            elif live[1] == "browser" and given:
                wanted = ("window", given)
            else:
                continue
            for former, name in self.names.keys(prefix).items():
                old = BROWSER_ITEM.fullmatch(former[len(f"app:{parts[2]}/"):])
                if old and old[2] != live[2] and name[:2] == wanted:
                    result.append("/apps/" + former[len("app:"):])
        return result

    def window_client(self, target, source, expected_server=None, session=None):
        if session is not None:
            key = SESSION_KEY.fullmatch(session)
            if not key or key[2] != target.partition(":")[0] or (expected_server and key[1] != expected_server):
                raise ValueError("This window does not belong to the requested tmux session.")
            expected_server = key[1]
        clients = self.clients(expected_server, target=target)
        if session is not None:
            client = self.session_client(clients, session, source)
        elif source:
            client = self.source_tab(source, clients)["tty"]
            if clients[client].target.partition(":")[0] != target.partition(":")[0]:
                raise ValueError("The tmux session changed. Refresh and try again.")
        else:
            client = self.choose_client(clients)
        return client, clients

    @staticmethod
    def change_session_window(target, session, identity, name=None):
        # Recheck inside the same tmux command queue as the mutation. The server,
        # client or tty can change while macOS brings an iTerm window forward.
        if not re.fullmatch(r"[0-9]+/[0-9]+", identity):
            raise ValueError("The chosen tmux client is unavailable.")
        server_session = "#{==:" + TMUX_SERVER + "/#{session_id}," + session + "}"
        same_client = "#{==:" + CLIENT_IDENTITY + "," + identity + "}"
        attached = "#{L:#{?#{&&:" + same_client + ",#{==:#{client_session},#{session_name}}},1,}}"
        condition = "#{&&:" + server_session + "," + attached + "}"
        dest = shlex.quote(target)
        command = f"select-window -t {dest}"
        if name is not None:
            # if-shell -F never invokes a shell, but its branch has one more tmux
            # parse. Octal escapes in a quoted tmux argument carry arbitrary UTF-8
            # without turning quotes, semicolons, or variables into command syntax.
            encoded = "".join(f"\\{byte:03o}" for byte in name.encode())
            command = f'rename-window -t {dest} -- "{encoded}"'
        command += f" ; display-message -p -t {dest} 'ok:#{{window_name}}'"
        result = run("tmux", "if-shell", "-F", "-t", target, condition, command)
        if not result.startswith("ok:"):
            raise ValueError("The tmux client or session changed. Choose the client and try again.")
        return window_name(result[3:])

    def rename_window(self, target, name, source=None, expected_server=None, session=None):
        if (not TARGET.fullmatch(target) or not isinstance(name, str) or not name.strip()
                or len(name) > 128 or any(unicodedata.category(c) in {"Cc", "Cs", "Zl", "Zp"} for c in name)):
            raise ValueError("Use a single-line window name of 1–128 characters.")
        tty, clients = self.window_client(target, source, expected_server, session)
        # rename-window expands tmux formats. Its command parser also treats a
        # final semicolon as a separator, even when passed in a separate argv.
        literal = name.replace("#", "##")
        if session is not None:
            actual = self.change_session_window(target, session, clients[tty].identity, literal)
        else:
            if literal.endswith(";"):
                literal = literal[:-1] + r"\;"
            actual = window_name(run("tmux", "rename-window", "-t", target, "--", literal, ";",
                                     "display-message", "-p", "-t", target, "#{window_name}"))
        if actual != name:
            raise ValueError("tmux did not keep that name. Try again.")
        return actual

    def action(self, path, source=None, session=None):
        pinned = PINNED_WINDOW.fullmatch(path)
        if pinned:
            path = "/window/" + pinned[2]
        if path.startswith("/mic/"):
            parts = path.split("/")
            if len(parts) != 4 or not SESSION_ID.fullmatch(parts[2]) or parts[3] not in {"start", "start-send", "keep", "finish", "stop"}:
                raise ValueError("Invalid dictation request")
            self.dictation.command(parts[2].lower(), parts[3])
        elif path == "/mic":
            if self.dictation.owner:
                raise ValueError("Finish the current recording first.")
            superwhisper_record()
        elif path in ("/slack/todos", "/slack/unread-activity", "/slack/unread-threads"):
            self.mac_apps.call({"op": "slackView", "app": APPS["slack"], "view": path.rsplit("/", 1)[1]})
        elif path.startswith("/slack/channel/"):
            match = re.fullmatch(r"/slack/channel/(" + slack_targets.TEAM + ")/(" + slack_targets.CHANNEL + ")", path)
            if not match:
                raise ValueError("Invalid Slack channel")
            self.mac_apps.call({"op": "chat", "app": APPS["slack"],
                                "url": f"slack://channel?team={match[1]}&id={match[2]}"})
        elif path.startswith("/chat/"):
            parts = path.split("/")
            ids = opencode.SESSION_ID if parts[2:3] == ["opencode"] else SESSION_ID
            if len(parts) != 4 or parts[2] not in conversations.ROUTES or not ids.fullmatch(parts[3]):
                raise ValueError("Invalid conversation")
            bundle, prefix = conversations.ROUTES[parts[2]]
            self.mac_apps.call({"op": "chat", "app": bundle, "url": prefix + parts[3]})
        elif path.startswith("/tab/"):
            self.focus_tab(path[5:])
        elif path.startswith("/apps/"):
            self.mac_target(path)
        elif path.startswith("/app/"):
            self.activate(path[5:])
        elif path.startswith("/window/") and TARGET.fullmatch(path[8:]):
            target = path[8:]
            client, clients = self.window_client(target, source, pinned[1] if pinned else None, session)
            uses_iterm = self.terminal.lower() in {"iterm", "iterm2", "iterm.app", "iterm2.app"}
            if (session is not None and (source or uses_iterm)) or (not source and uses_iterm):
                source = self.iterm_source(client, clients)
            if source and self.focus_tab(source) != client:
                raise ValueError("The chosen terminal changed. Choose a tmux client again.")
            if session is not None:
                self.change_session_window(target, session, clients[client].identity)
            else:
                run("tmux", "switch-client", "-c", client, "-t", target)
            if not source:
                self.activate("terminal")
        else:
            raise ValueError("Unknown action")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    timeout = 15

    def log_message(self, *args):
        pass

    def reply(self, status, value):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def authorized(self):
        return hmac.compare_digest(self.headers.get("Authorization", "").encode(),
                                   self.server.authorization)

    def handle_api(self, post):
        if not self.authorized():
            self.close_connection = True
            return self.reply(401, {"error": "Check the pairing code shown on the Mac."})
        pinned = PINNED_RENAME.fullmatch(self.path) if post else None
        rename = pinned or (RENAME.fullmatch(self.path) if post else None)
        lengths = self.headers.get_all("Content-Length", [])
        length = lengths[0] if lengths else "0"
        if ("Transfer-Encoding" in self.headers or len(lengths) > 1 or not re.fullmatch(r"[0-9]{1,4}", length)
                or (rename and not 0 < int(length) <= 2048) or (not rename and length != "0")):
            self.close_connection = True
            return self.reply(400, {"error": "Invalid request length"})
        try:
            if rename:
                body = self.rfile.read(int(length))
                if len(body) != int(length):
                    self.close_connection = True
                    raise ValueError("Incomplete window name")
                if self.headers.get_content_type() != "application/json":
                    raise ValueError("Expected a JSON window name")
                try:
                    data = json.loads(body.decode("utf-8"))
                except (ValueError, RecursionError):
                    raise ValueError("Invalid window name") from None
                if not isinstance(data, dict) or set(data) != {"name"}:
                    raise ValueError("Expected a window name")
            source = self.headers.get("X-Bunny-Hop-Source")
            if source and not SESSION_ID.fullmatch(source):
                raise ValueError("Invalid tmux source")
            keys = self.headers.get_all("X-Bunny-Hop-Session", [])
            session = keys[0] if keys else None
            if len(keys) > 1 or (session is not None and session != "auto" and not SESSION_KEY.fullmatch(session)):
                raise ValueError("Invalid tmux session")
            if post:
                response = {}
                with self.server.deck.action_lock:
                    # A queued or partially read request can outlive a Mac-side disconnect.
                    if not self.authorized():
                        self.close_connection = True
                        return self.reply(401, {"error": "The Mac disconnected this phone."})
                    path, source, session = self.server.deck.follow_restart(self.path, source, session)
                    pinned = PINNED_RENAME.fullmatch(path) if pinned else None
                    if pinned:
                        response["name"] = self.server.deck.rename_window(pinned[2], data["name"], source, pinned[1], session)
                    elif rename:
                        response["name"] = self.server.deck.rename_window(rename[1], data["name"], source, session=session)
                    else:
                        self.server.deck.action(path, source, session)
                self.reply(200, response)
            elif self.path in ("/state", "/focus"):
                details = self.headers.get("X-Bunny-Hop-Focus", "")
                if details and (len(details) > 4096 or not re.fullmatch(r"[a-zA-Z0-9._,-]+", details)):
                    raise ValueError("Invalid focus request")
                if self.path == "/focus":
                    return self.reply(200, {"focusRoutes": self.server.deck.focus_routes(details.split(","))})
                wanted = codex_activity.watch_ids(self.headers.get_all("X-Bunny-Hop-Codex", []))
                sessions = codex_activity.watch_ids(self.headers.get_all("X-Bunny-Hop-Claude-Code", []))
                tabs = codex_activity.watch_ids(self.headers.get_all("X-Bunny-Hop-Tabs", []))
                openers = opencode_ids(self.headers.get_all("X-Bunny-Hop-OpenCode", []))
                if details:
                    state = self.server.deck.state(source, session, focus=details.split(","))
                    state["focusPolling"] = True
                else:
                    state = self.server.deck.state(source, session)
                # Phones compare this with the companion version they need and ask for an update when it is older.
                state["macVersion"] = MAC_VERSION
                if wanted is None or wanted:
                    state["codexActivity"] = self.server.deck.codex.snapshot(wanted)
                if sessions is None or sessions:
                    state["claudeCodeActivity"] = self.server.deck.claude_code_activity(sessions)
                if tabs:
                    state["tabActivity"] = self.server.deck.tab_activity(tabs)
                if openers is None or openers:
                    state["openCodeActivity"] = self.server.deck.opencode.by_session(openers)
                self.reply(200, state)
            elif self.path == "/apps" or self.path.startswith("/apps/"):
                self.reply(200, self.server.deck.mac_target(self.path, listing=True))
            elif (icon := re.fullmatch(r"/icons/([a-zA-Z0-9._-]{1,255})", self.path)):
                self.reply(200, self.server.deck.mac_apps.call({"op": "icon", "app": icon[1]}))
            elif self.path in ("/slack/current", "/slack/clipboard"):
                def current():
                    return self.server.deck.mac_apps.call({"op": "slackLocation", "app": APPS["slack"]})
                if self.path == "/slack/current":
                    location = current()
                    target = slack_targets.channel_link(location["url"], lambda: location["team"])
                    target["name"] = location["name"]
                else:
                    target = slack_targets.channel_link(run("pbpaste"), lambda: current()["team"])
                self.reply(200, target)
            elif self.path == "/chats/codex":
                self.reply(200, {"items": conversations.recent_codex()})
            elif self.path == "/chats/claude-code":
                self.reply(200, {"items": conversations.recent_claude_code()})
            elif self.path == "/chats/opencode":
                self.reply(200, {"items": opencode.recent()})
            elif self.path == "/chats/clipboard":
                self.reply(200, conversations.chat_target(run("pbpaste")))
            elif self.path == "/tabs":
                self.reply(200, self.server.deck.discover_tabs())
            else:
                self.reply(404, {"error": "Unknown route"})
        except MissingTarget as exc:
            # The button's target is gone. Phones offer to pick the target again.
            self.reply(410, {"error": str(exc), "missing": True})
        except ValueError as exc:
            self.reply(400, {"error": str(exc)})

    def do_GET(self):
        self.handle_api(False)

    def do_POST(self):
        self.handle_api(True)


if __name__ == "__main__":
    raise SystemExit("Open the bunnyhop Mac companion to pair with your phone.")
