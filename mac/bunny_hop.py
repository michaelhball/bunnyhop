#!/usr/bin/env python3
"""The Deck: what the phones' requests read and do on the Mac, across tmux, iTerm, Mac apps, and agents."""
import re
import unicodedata
from threading import Lock

if __package__:
    from . import (claude_activity, codex_activity, commands, conversations, opencode, targets, terminal_activity,
                   tmux)
    from .dictation import Dictation
    from .iterm_focus import APP_SCRIPTS, ScriptWorker
    from .iterm_tabs import ItermTabs
    from .tmux_restarts import TmuxRestarts
    from .target_names import TargetNames
else:
    import claude_activity, codex_activity, commands, conversations, opencode, targets, terminal_activity, tmux
    from dictation import Dictation
    from iterm_focus import APP_SCRIPTS, ScriptWorker
    from iterm_tabs import ItermTabs
    from tmux_restarts import TmuxRestarts
    from target_names import TargetNames

# A browser tab or window button: its kind, the browser process it was pinned in, and the tab or window.
BROWSER_ITEM = re.compile(r"(tab|browser)_([0-9]+_[0-9.]+)_([0-9A-Za-z.-]+)")
SLACK = "com.tinyspeck.slackmacgap"


def superwhisper_record(verb):
    url = "superwhisper://record/" + verb
    commands.run("/usr/bin/open", "-g", "-b", "com.superduper.superwhisper", url)


class Deck:
    def __init__(self, terminal, names=None):
        self.terminal = terminal
        # Names behind tmux and iTerm IDs, so buttons pinned before a restart find the same-named targets.
        self.names = names or TargetNames()
        self.action_lock = Lock()
        self.restarts = TmuxRestarts(self.names)
        self.iterm = ItermTabs(self.names)
        self.mac_apps = ScriptWorker(*APP_SCRIPTS)
        self.focus_observer = ScriptWorker(*APP_SCRIPTS)
        self.claude = claude_activity.ClaudeActivity()
        self.codex = codex_activity.CodexActivity()
        self.programs = terminal_activity.TerminalActivity()
        self.opencode = opencode.OpenCodeActivity()
        self.dictation = Dictation(
            superwhisper_record,
            lambda op: self.mac_apps.call({"op": op}),
        )

    def session_client(self, clients, session, source):
        attached = {tty: client for tty, client in clients.items() if tmux.SESSION_KEY.fullmatch(client.session_key)
                    and (session == "auto" or client.session_key == session)}
        if not attached:
            raise tmux.ChooseTmuxClient("Attach a client to this tmux session, or choose another session.")
        if len(attached) == 1:
            return next(iter(attached))
        if source and (tty := self.iterm.client_tty(source, attached, clients)):
            return tty
        raise tmux.ChooseTmuxClient("Multiple tmux clients are attached. Choose the iTerm tab for this session.")

    def foreground(self, details):
        """Return the routes of what is in front on the Mac, the terminal in front, and {old route: live route} for
        browser buttons from before a restart that lead to the front tab or window."""
        try:
            focus = self.focus_observer.call({"op": "currentFocus", "details": details}, timeout=1)
        except ValueError:
            return [], None, {}
        routes = list(focus.get("routes", []))
        aliases = self.former_browser_routes(routes, focus)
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
        elif chat and chat[0] in conversations.ROUTES and chat[1] and targets.UUID.fullmatch(chat[1]):
            routes.insert(0, f"/chat/{chat[0]}/{chat[1].lower()}")
        return routes, focus.get("tty"), aliases

    @staticmethod
    def add_focused_tmux(routes, client):
        if client and tmux.INSTANCE.fullmatch(client.instance) and tmux.TARGET.fullmatch(client.target):
            routes.insert(0, f"/tmux/{client.instance}/{client.target}")

    def claude_code_activity(self, wanted):
        return conversations.claude_code_activity(wanted, self.claude.by_session())

    def focus_routes(self, details):
        routes, tty, aliases = self.foreground(details)
        if tty and "tmux" in details:
            try:
                self.add_focused_tmux(routes, tmux.clients().get(tty))
            except ValueError:
                pass  # iTerm may be in front without an attached tmux server.
        if any(route.startswith("/tmux/") for route in routes) and self.names.keys("window:"):
            aliases |= self.restarts.former_routes(self.restarts.windows(fresh_for=5))
        return self.with_former_routes(routes, aliases)

    def state(self, source=None, session="auto", focus=None):
        response = {"windows": [], "pinWindows": [], "notice": ""}
        tty_in_focus, aliases = None, {}
        if focus is not None:
            response["focusRoutes"], tty_in_focus, aliases = self.foreground(focus)
        try:
            clients, window_rows = tmux.clients_and_windows()
            live = self.restarts.remember([tmux.LiveWindow(row.instance, row.target, row.index, row.session, row.name)
                                          for row in window_rows])
            # A page's tmux session and tab may date from before a restart. The page learns the ones that show it now.
            requested = source
            session, source = self.restarts.live_session(session, live), self.iterm.current(source)
            if source and source != requested:
                response["sourceTab"] = source
            if tty_in_focus:
                self.add_focused_tmux(response["focusRoutes"], clients.get(tty_in_focus))
            selected = None
            try:
                selected = clients[self.session_client(clients, session, source)]
            except ValueError as exc:
                response.update(notice=str(exc), needsTmuxClient=True)
            sessions = {c.session_id for c in clients.values() if tmux.SESSION_KEY.fullmatch(c.session_key)}
            windows = self.read_windows(window_rows, selected.target if selected else None, sessions)
            response["pinWindows"] = [{k: w[k] for k in ("pinRoute", "name", "agentStatus", "agent", "program") if k in w}
                                      for w in windows if "pinRoute" in w]
            # Buttons pinned before a tmux restart show the window that has their names now.
            former = self.restarts.former_routes(live)
            aliases |= former
            pins = {pin["pinRoute"]: pin for pin in response["pinWindows"]}
            response["pinWindows"] += [{**pins[now], "pinRoute": route} for route, now in former.items() if now in pins]
            if selected:
                response["sessionKey"] = selected.session_key
                response["windows"] = [w for w in windows if w["target"].partition(":")[0] == selected.session_id]
        except ValueError as exc:
            response.update(notice=str(exc), needsTmuxClient=True)
        if "focusRoutes" in response:
            response["focusRoutes"] = self.with_former_routes(response["focusRoutes"], aliases)
        return response

    def with_former_routes(self, routes, aliases):
        """Follow each focused route with the routes of buttons pinned before a restart that lead to it now, so
        those buttons get the outline too. aliases holds {old route: live route} for tmux and browser buttons; iTerm
        tab buttons are added here."""
        if any(route.startswith("/tab/") for route in routes):
            aliases = aliases | self.iterm.former_routes()
        former = {}
        for old, live in aliases.items():
            former.setdefault(live, []).append(old)
        return [each for route in routes for each in (route, *former.get(route, ()))]

    def read_windows(self, rows, active, sessions):
        windows, terminals, window_panes, window_ttys, codex, openers = [], {}, {}, {}, {}, {}
        for target, session, index, name, command, instance, terminal, title in rows:
            if sessions is not None and target.partition(":")[0] not in sessions:
                continue
            item = dict(target=target, name=tmux.window_name(name), detail=f"{session} · window {index} · {command}",
                        active=target == active)
            if tmux.INSTANCE.fullmatch(instance):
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
            if status := activity.get(window_panes.get(item["target"])):
                item.update(agentStatus=status, agent="claude")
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
        shown = self.iterm.shown(ids)
        tabs = {tab["tty"]: (key, tab) for key, tab in shown.values()}
        claude = self.claude.by_terminal(tabs)
        programs = self.programs.snapshot(tabs)
        # Claude Code and Codex report their status to iTerm. iTerm keeps a status after the agent quits, so it
        # counts only while the agent runs in front.
        agents = {tty for tty, program in programs.items() if program in ("claude", "codex")}
        reported = self.iterm.session_status.snapshot({tabs[tty][0]: (tabs[tty][1].get("windowId"),
                                                                       tabs[tty][1].get("tabIndex"))
                                                       for tty in agents})
        activity = {}
        for tty, (key, tab) in tabs.items():
            program = programs.get(tty)
            if tty in agents and key in reported:
                activity[key] = {"status": reported[key], "agent": program}
            elif tty in claude:
                activity[key] = {"status": claude[tty], "agent": "claude"}
            elif program == "opencode":
                # OpenCode names its session in the terminal title, which iTerm reports as the tab's name.
                activity[key] = {"status": self.opencode.by_title(tab.get("name", "")) or "idle", "agent": "opencode"}
            elif program and program not in terminal_activity.OWN_STATUS:
                activity[key] = {"status": "busy", "agent": "program", "program": program}
        return {requested: activity[key] for requested, (key, _) in shown.items() if key in activity}

    def list_apps(self, path):
        """List the open Mac apps for /apps, an app's windows for /apps/<app>, or a browser's tabs for
        /apps/<app>/tabs."""
        if path == "/apps":
            return self.mac_apps.call({"op": "apps"})
        app = targets.parse(path)
        if not isinstance(app, targets.MacApp) or app.item not in (None, "tabs"):
            raise ValueError("Invalid window list")
        if app.item == "tabs":
            return self.remember_browser(app.app, self.mac_apps.call({"op": "browserTabs", "app": app.app}, timeout=45))
        return self.remember_browser(app.app, self.mac_apps.call({"op": "windows", "app": app.app, "window": None},
                                                                 timeout=45))

    def focus_app(self, app):
        """Bring a Mac app, or one of its windows or tabs, forward. A window or tab from before the app restarted
        leads to the one with its remembered title, given name, or address."""
        request = {"op": "focus", "app": app.app, "window": app.item}
        if app.item and (remembered := self.remembered_browser(app.app, app.item)):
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

    def former_browser_routes(self, routes, focus):
        """Return {old route: live route} for browser tab and window buttons from before the browser restarted that
        lead to the front tab or window now: a tab at the same address, or a window with the same given name. A front
        tab that navigated keeps its remembered address current."""
        address, given = focus.get("frontAddress"), focus.get("frontGiven")
        aliases = {}
        for route in routes:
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
                    aliases["/apps/" + former[len("app:"):]] = route
        return aliases

    def window_client(self, target, source, session, server):
        """Return the client that shows a tmux window's session, checking the window belongs to that session."""
        key = tmux.SESSION_KEY.fullmatch(session or "")
        if not key or key[2] != target.partition(":")[0] or key[1] != server:
            raise ValueError("This window does not belong to the requested tmux session.")
        clients = tmux.clients(server, target=target)
        return self.session_client(clients, session, source), clients

    def rename_window(self, target, name, source, server, session):
        if (not tmux.TARGET.fullmatch(target) or not isinstance(name, str) or not name.strip()
                or len(name) > 128 or any(unicodedata.category(c) in {"Cc", "Cs", "Zl", "Zp"} for c in name)):
            raise ValueError("Use a single-line window name of 1–128 characters.")
        tty, clients = self.window_client(target, source, session, server)
        # rename-window expands tmux formats, so a literal # is written twice.
        actual = tmux.change_session_window(target, session, clients[tty].identity, name.replace("#", "##"))
        if actual != name:
            raise ValueError("tmux did not keep that name. Try again.")
        return actual

    def follow(self, target, source, session):
        """Replace a tmux window, tmux session, or iTerm tab from before a restart with the live one that has the same
        names."""
        target, session = self.restarts.follow(target, session)
        return target, self.iterm.current(source), session

    def tap(self, route, source=None, session=None):
        """Open a button's target on the Mac. source and session are the iTerm tab and tmux session of the button's
        page."""
        target = targets.parse(route)
        if isinstance(target, targets.Rename):
            raise ValueError("Expected a window name")
        self.open_target(*self.follow(target, source, session))

    def rename(self, route, name, source=None, session=None):
        """Rename the tmux window of a button's rename route, and return the name tmux kept."""
        target = targets.parse(route)
        if not isinstance(target, targets.Rename):
            raise ValueError("Unknown action")
        window, source, session = self.follow(target.window, source, session)
        return self.rename_window(window.window, name, source, window.server, session)

    def open_target(self, target, source=None, session=None):
        """Bring a target forward on the Mac, or take a dictation step. source and session are the iTerm tab and tmux
        session of the page a tmux window's button is on."""
        match target:
            case targets.TmuxWindow():
                self.select_window(target.window, source, session, target.server)
            case targets.Recording():
                self.dictation.command(target.token, target.verb)
            case targets.SlackView():
                self.mac_apps.call({"op": "slackView", "app": SLACK, "view": target.view})
            case targets.SlackChannel():
                self.mac_apps.call({"op": "chat", "app": SLACK,
                                    "url": f"slack://channel?team={target.team}&id={target.channel}"})
            case targets.Chat():
                bundle, prefix = conversations.ROUTES[target.kind]
                self.mac_apps.call({"op": "chat", "app": bundle, "url": prefix + target.id})
            case targets.ItermTab():
                self.iterm.select(target.id)
            case targets.MacApp():
                self.focus_app(target)

    def select_window(self, target, source, session, server):
        """Show a tmux window in the terminal tab of the client that shows its session."""
        client, clients = self.window_client(target, source, session, server)
        if source or self.terminal == "iTerm":
            source = self.iterm.source(client, clients)
        if source and self.iterm.select(source) != client:
            raise ValueError("The chosen terminal changed. Choose a tmux client again.")
        tmux.change_session_window(target, session, clients[client].identity)
        if not source:
            self.mac_apps.call({"op": "focus", "name": self.terminal})


if __name__ == "__main__":
    raise SystemExit("Open the bunnyhop Mac companion to pair with your phone.")
