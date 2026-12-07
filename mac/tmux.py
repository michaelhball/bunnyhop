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
CLIENT_FORMAT = "#{client_tty}\t#{session_id}:#{window_id}\t" + CLIENT_IDENTITY + "\t" + SERVER + "\t#{client_session}"
# The active pane's title comes last because a program can put a tab in it.
WINDOW_FORMAT = "\t".join(("#{session_id}:#{window_id}", "#{session_name}", "#{window_index}", "#{window_name}",
                           "#{pane_current_command}", SERVER, "#{pane_id}=#{pane_tty}", "#{pane_title}"))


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


class Window(NamedTuple):
    """A window on the tmux server: the server, the session and window IDs ($1:@2), the window's position, session
    name, and window name, and the command, pane and terminal (%3=/dev/ttys004), and title of its active pane."""
    instance: str
    target: str
    index: str
    session: str
    name: str
    command: str = ""
    terminal: str = ""
    title: str = ""

    @property
    def route(self):
        return f"/tmux/{self.instance}/{self.target}"

    @property
    def session_key(self):
        return f"{self.instance}/{self.target.partition(':')[0]}"

    @classmethod
    def parse(cls, row):
        """Read one WINDOW_FORMAT row. Return None for a row of another shape."""
        fields = row.split("\t", 7)
        if len(fields) == 7:
            fields.append("")
        if len(fields) != 8:
            return None
        target, session, index, name, command, instance, terminal, title = fields
        return cls(instance, target, index, session, name, command, terminal, title)


def clients(expected_server=None, *, target=None):
    """Return the attached clients by terminal. With expected_server or target, first check that the server is the
    same one and that the window still exists."""
    args = ["list-clients", "-F", CLIENT_FORMAT]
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


def read():
    """Read the attached clients by terminal and every window on the tmux server. Raise ValueError when no tmux server
    runs."""
    # tmux executes both queries with a single connection to its server.
    rows = commands.run("tmux", "list-clients", "-F", "client\t" + CLIENT_FORMAT, ";",
                        "list-windows", "-a", "-F", "window\t" + WINDOW_FORMAT).split("\n")
    clients = parse_clients(row[len("client\t"):] for row in rows if row.startswith("client\t"))
    windows = [window for row in rows if row.startswith("window\t") and (window := Window.parse(row[len("window\t"):]))]
    return clients, windows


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
