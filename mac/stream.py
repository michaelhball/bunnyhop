"""Keep a phone's screen current over one long-lived reply: the Mac sends the state of the page the phone shows, then
each change, one JSON object per line."""
import threading
import time
from dataclasses import dataclass

if __package__:
    from . import conversations, targets, tmux
else:
    import conversations, targets, tmux

ITERM = "com.googlecode.iterm2"
SLACK = "com.tinyspeck.slackmacgap"
# A stream checks what is in front this often, and reads the rest of the state this often.
FOCUS_EVERY = 0.35
STATE_EVERY = 1.5
# What is in front changes within moments of a tap, so after a tap a stream checks it this often, for this long.
TAP_FOCUS_EVERY = 0.09
TAP_FOCUS_FOR = 2.0
# A stream with nothing new sends an empty object this often, so the phone can tell the Mac is still there.
HEARTBEAT_EVERY = 5.0
MAX_BUTTONS = 96
# The fields of the state that a live page shows.
PAGE = ("windows", "notice", "needsTmuxClient", "sessionKey", "sourceTab")


@dataclass(frozen=True)
class Subscription:
    """What a phone shows: for a live page, its iTerm tab and tmux session; and the routes of the page's buttons."""
    source: str | None
    session: str
    live: bool
    buttons: tuple  # (route, target) for each button route the Mac can read

    @classmethod
    def parse(cls, data):
        """Read a phone's subscription. Routes no button can have are left out, so they show no status."""
        if not isinstance(data, dict) or not set(data) <= {"source", "session", "live", "routes"}:
            raise ValueError("Invalid subscription")
        source = data.get("source") or None
        if source is not None and not (isinstance(source, str) and targets.UUID.fullmatch(source)):
            raise ValueError("Invalid iTerm tab")
        session = data.get("session") or "auto"
        if not isinstance(session, str) or (session != "auto" and not tmux.SESSION_KEY.fullmatch(session)):
            raise ValueError("Invalid tmux session")
        live, routes = data.get("live", False), data.get("routes", [])
        if not isinstance(live, bool) or not isinstance(routes, list) or len(routes) > MAX_BUTTONS \
                or not all(isinstance(route, str) for route in routes):
            raise ValueError("Invalid subscription")
        buttons = {}
        for route in routes:
            try:
                buttons[route] = targets.parse(route)
            except ValueError:
                pass
        return cls(source, session, live, tuple(buttons.items()))

    def focus_details(self):
        """Return the apps whose front window or tab the Mac reads closely, because a button leads into them. An
        empty list means the page has nothing to outline."""
        if not self.live and not self.buttons:
            return []
        details = {"app"}
        if self.live:
            details |= {ITERM, "tmux"}
        for _, target in self.buttons:
            match target:
                case targets.TmuxWindow():
                    details |= {ITERM, "tmux"}
                case targets.ItermTab():
                    details.add(ITERM)
                case targets.Chat():
                    details.add(conversations.ROUTES[target.kind][0])
                case targets.SlackChannel() | targets.SlackView():
                    details.add(SLACK)
                case targets.MacApp() if target.item:
                    details.add(target.app)
        return sorted(details)


def snapshot(deck, subscription):
    """Return the full state for a subscription: the live page's tmux windows, each button's status by route, and
    the routes of what is in front."""
    details = subscription.focus_details()
    state = deck.state(subscription.source, subscription.session, focus=details or None)
    return {"page": page(state) if subscription.live else {}, "buttons": button_states(deck, subscription, state),
            "focus": state.get("focusRoutes", [])}


def page(state):
    """Return the fields of a state that a live page shows: its tmux session's windows, or why it shows none."""
    return {key: state[key] for key in PAGE if key in state}


def button_states(deck, subscription, state):
    """Return {route: status} for the buttons that have one: a tmux window's name and the agent or program working
    in it, an iTerm tab's agent or program, and a Codex chat's or Claude Code or OpenCode session's status."""
    chats = {route: target for route, target in subscription.buttons if isinstance(target, targets.Chat)}
    codex = {target.id.lower() for target in chats.values() if target.kind == "codex"}
    claude_code = {target.id.lower() for target in chats.values() if target.kind == "claude-code"}
    opencode = {target.id for target in chats.values() if target.kind == "opencode"}
    tabs = {target.id.lower() for _, target in subscription.buttons if isinstance(target, targets.ItermTab)}
    statuses = {"codex": deck.codex.snapshot(codex) if codex else {},
                "claude-code": deck.claude_code_activity(claude_code) if claude_code else {},
                "opencode": deck.opencode.by_session(opencode) if opencode else {}}
    tab_activity = deck.tab_activity(tabs) if tabs else {}
    windows = {pin["pinRoute"]: pin for pin in state.get("pinWindows", [])}
    buttons = {}
    for route, target in subscription.buttons:
        match target:
            case targets.TmuxWindow() if route in windows:
                window = windows[route]
                buttons[route] = {"name": window["name"], **{key: window[key] for key in ("agent", "program") if key in window}}
                if "agentStatus" in window:
                    buttons[route]["status"] = window["agentStatus"]
            case targets.Chat() if target.kind in statuses:
                key = target.id if target.kind == "opencode" else target.id.lower()
                if status := statuses[target.kind].get(key):
                    buttons[route] = {"status": status}
            case targets.ItermTab() if target.id.lower() in tab_activity:
                buttons[route] = dict(tab_activity[target.id.lower()])
    return buttons


def changes(old, new):
    """Return what differs between two states: the page and focus whole, and the buttons by route, with None for a
    button that no longer has a status."""
    delta = {key: new[key] for key in ("page", "focus") if new[key] != old[key]}
    buttons = {route: entry for route, entry in new["buttons"].items() if old["buttons"].get(route) != entry}
    buttons |= {route: None for route in old["buttons"] if route not in new["buttons"]}
    if buttons:
        delta["buttons"] = buttons
    return delta


class Streams:
    """The phones' open streams: one per paired phone, and a signal that wakes them after a tap."""

    def __init__(self):
        self.changed = threading.Condition()
        self.taps = 0
        self.tapped_at = float("-inf")
        self.owners = {}

    def tapped(self):
        """Wake every stream: a tap changes what is in front and often the state too."""
        with self.changed:
            self.taps += 1
            self.tapped_at = time.monotonic()
            self.changed.notify_all()

    def open(self, owner):
        """Start a stream for a phone, and end the phone's earlier stream. Return a function that says whether this
        stream is still the phone's."""
        with self.changed:
            generation = self.owners.get(owner, 0) + 1
            self.owners[owner] = generation
            self.changed.notify_all()
        return lambda: self.owners.get(owner) == generation

    def wait(self, seen_taps, timeout):
        """Wait until a tap after seen_taps, or timeout seconds. Return the tap count and when the last tap was."""
        with self.changed:
            if self.taps == seen_taps:
                self.changed.wait(timeout)
            return self.taps, self.tapped_at


def serve(deck, subscription, version, write, alive, clock=time.monotonic):
    """Write the Mac's version with the full state, then each change, until alive() is false or write raises. Read
    what is in front every FOCUS_EVERY seconds, every TAP_FOCUS_EVERY seconds just after a tap, and the rest every
    STATE_EVERY seconds."""
    details = subscription.focus_details()
    streams = deck.streams
    taps = streams.taps
    last = snapshot(deck, subscription)
    write({"macVersion": version, **last})
    now = clock()
    next_state, written_at = now + STATE_EVERY, now
    while True:
        after_tap = clock() - streams.tapped_at < TAP_FOCUS_FOR
        seen, tapped_at = streams.wait(taps, TAP_FOCUS_EVERY if after_tap else FOCUS_EVERY)
        if not alive():
            return
        now = clock()
        if seen != taps:
            # The tap may have changed the windows and statuses, not only what is in front.
            taps, next_state = seen, now
        if now >= next_state:
            new = snapshot(deck, subscription)
            next_state = now + STATE_EVERY
        elif details:
            new = {**last, "focus": deck.focus_routes(details)}
        else:
            new = last
        delta = changes(last, new)
        if delta or now - written_at >= HEARTBEAT_EVERY:
            write(delta)
            written_at = now
        last = new
