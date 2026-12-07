"""Read the tmux server's clients and windows, and select or rename a window through the client that shows it."""
import re
import shlex
from typing import NamedTuple

if __package__:
    from . import commands
    from .iterm_focus import MissingTarget
else:
    import commands
    from iterm_focus import MissingTarget

TARGET = re.compile(r"\$[0-9]+:@[0-9]+")
SERVER = "#{pid}-#{start_time}"
INSTANCE = re.compile(r"[0-9]+-[0-9]+")
SESSION_KEY = re.compile(r"(" + INSTANCE.pattern + r")/(\$[0-9]+)")
PINNED_WINDOW = re.compile(r"/tmux/(" + INSTANCE.pattern + ")/(" + TARGET.pattern + ")")
PINNED_RENAME = re.compile(PINNED_WINDOW.pattern + "/rename")
CLIENT_IDENTITY = "#{client_pid}/#{client_created}"
CLIENT_FORMAT = "#{client_tty}\t#{session_id}:#{window_id}\t" + CLIENT_IDENTITY + "\t" + SERVER
WINDOW_FORMAT = "#{session_id}:#{window_id}\t#{session_name}\t#{window_index}\t#{window_name}\t#{pane_current_command}"
ACTIVE_TERMINAL = "#{pane_id}=#{pane_tty}"


def window_name(value):
    # tmux vis-escapes a literal backslash and a dollar before a variable name.
    return re.sub(r"\\\$(?=[a-zA-Z_{])", "$", value.replace("\\\\", "\\"))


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


class WindowRow(NamedTuple):
    """One window from the state query's list-windows rows: WINDOW_FORMAT, the server, the active pane, its title."""
    target: str
    session: str
    index: str
    name: str
    command: str
    instance: str
    terminal: str
    title: str

    @classmethod
    def parse(cls, rows):
        windows = []
        for row in rows:
            if not row.startswith("window\t"):
                continue
            # The active pane's title comes last because a program can put a tab in it.
            fields = row[len("window\t"):].split("\t", 7)
            if len(fields) == 7:
                fields.append("")
            if len(fields) == 8:
                windows.append(cls(*fields))
        return windows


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


def clients(expected_server=None, *, target=None, include_session_name=False):
    """Return the attached clients by terminal. With expected_server or target, first check that the server is the
    same one and that the window still exists."""
    fmt = CLIENT_FORMAT + ("\t#{client_session}" if include_session_name else "")
    args = ["list-clients", "-F", fmt]
    if target:
        # tmux may resolve a missing window to the session's active window.
        # Compare the resolved IDs before we bring any Mac window forward.
        args = ["display-message", "-p", "-t", target, "#{session_id}:#{window_id}", ";", *args]
    if expected_server:
        args = ["display-message", "-p", SERVER, ";", *args]
    # tmux separates records with LF. Other Unicode line separators may be
    # part of a name and must not break its association with the client tty.
    rows = commands.run("tmux", *args).split("\n")
    if expected_server and (not rows or rows.pop(0) != expected_server):
        raise MissingTarget("tmux restarted, so this button’s window is gone.")
    if target and (not rows or rows.pop(0) != target):
        raise MissingTarget("This tmux window has closed.")
    return parse_clients(rows)


def parse_clients(rows):
    found = {}
    for row in rows:
        if row:
            tty, target, identity, *metadata = row.split("\t", 4)
            found[tty] = TmuxClient(target, identity, *metadata)
    return found


def live_windows():
    """List every window on the tmux server, or none when no server runs."""
    fields = (SERVER, "#{session_id}:#{window_id}", "#{window_index}", "#{session_name}", "#{window_name}")
    try:
        rows = commands.run("tmux", "list-windows", "-a", "-F", "\t".join(fields)).split("\n")
    except ValueError:
        rows = []
    return [LiveWindow(*parts) for row in rows if len(parts := row.split("\t", 4)) == 5]


def clients_and_windows():
    """Read the attached clients and every window, with each window's active pane and its title."""
    # tmux executes both queries with a single connection to its server.
    rows = commands.run("tmux", "list-clients", "-F", "client\t" + CLIENT_FORMAT, ";",
                        "list-windows", "-a", "-F", "\t".join(("window", WINDOW_FORMAT, SERVER,
                                                                 ACTIVE_TERMINAL, "#{pane_title}"))).split("\n")
    return parse_clients(row[len("client\t"):] for row in rows if row.startswith("client\t")), WindowRow.parse(rows)


def change_session_window(target, session, identity, name=None):
    """Select a window, or rename it when a name is given, while the client still shows its session. Return the
    window's name."""
    # Recheck inside the same tmux command queue as the mutation. The server,
    # client or tty can change while macOS brings an iTerm window forward.
    if not re.fullmatch(r"[0-9]+/[0-9]+", identity):
        raise ValueError("The chosen tmux client is unavailable.")
    server_session = "#{==:" + SERVER + "/#{session_id}," + session + "}"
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
    result = commands.run("tmux", "if-shell", "-F", "-t", target, condition, command)
    if not result.startswith("ok:"):
        raise ValueError("The tmux client or session changed. Choose the client and try again.")
    return window_name(result[3:])
