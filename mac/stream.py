"""Keep a phone's screen current over one long-lived reply: the Mac sends the state of the page the phone shows, then
each change, one JSON object per line."""
import threading
import time
import traceback
from dataclasses import dataclass

if __package__:
    from . import conversations, targets, tmux
else:
    import conversations, targets, tmux

ITERM = "com.googlecode.iterm2"
SLACK = "com.tinyspeck.slackmacgap"
# The streams' reader checks what is in front this often, and reads the rest of the state this often.
FOCUS_EVERY = 0.35
STATE_EVERY = 1.5
# What is in front changes within moments of a tap, so after a tap the reader checks it this often, for this long.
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
    """The phones' open streams, and one thread that reads the Mac for all of them. Each pass reads what is in front
    once, for the apps that every stream's buttons lead into, and every STATE_EVERY seconds, or right after a tap, the
    full state of each page the streams show. Each stream then writes what changed on its page."""

    def __init__(self, deck, clock=time.monotonic):
        self.deck, self.clock = deck, clock
        self.changed = threading.Condition()
        self.taps = self.switches = self.passes = 0
        self.tapped_at = float("-inf")
        self.owners = {}  # {phone: the number of its current stream}
        self.pages = {}  # {stream: Subscription}
        self.states = {}  # {stream: its page's latest state}
        self.stale = False  # whether a page's state predates a tap or switch, so the next pass reads every page in full
        self.reader = None

    def tapped(self):
        """Read every page at once: a tap changes what is in front and often the rest of the state too."""
        with self.changed:
            self.taps += 1
            self.tapped_at = self.clock()
            self.changed.notify_all()

    def switched(self):
        """Read what is in front at once: another app has come to the front."""
        with self.changed:
            self.switches += 1
            self.changed.notify_all()

    def open(self, owner):
        """Start a stream for a phone, and end the phone's earlier stream. Return a function that says whether this
        stream is still the phone's."""
        with self.changed:
            generation = self.owners.get(owner, 0) + 1
            self.owners[owner] = generation
            self.changed.notify_all()
        return lambda: self.owners.get(owner) == generation

    def events(self):
        """Return the number of taps and app switches so far."""
        with self.changed:
            return self.taps, self.switches

    def watch(self, subscription, state, events):
        """Add a stream for a page whose full state is state, read when events() was events, and start the reader if
        it is not running. Return the stream's key and the number of passes so far."""
        key = object()
        with self.changed:
            self.pages[key], self.states[key] = subscription, state
            if events != (self.taps, self.switches):
                self.stale = True
                self.changed.notify_all()
            if self.reader is None:
                self.reader = threading.Thread(target=self.read, args=(self.taps, self.switches), daemon=True)
                self.reader.start()
            return key, self.passes

    def unwatch(self, key):
        with self.changed:
            self.pages.pop(key, None)
            self.states.pop(key, None)

    def next(self, key, seen, timeout):
        """Wait up to timeout seconds for a pass after the seen one. Return the number of passes and the stream's
        page state."""
        with self.changed:
            if self.passes == seen:
                self.changed.wait(timeout)
            return self.passes, self.states[key]

    def read(self, taps, switches):
        """Read the Mac for the open streams until none is left. taps and switches count those the pages' states
        already show."""
        next_state = self.clock() + STATE_EVERY
        while True:
            with self.changed:
                if (self.taps, self.switches) == (taps, switches) and not self.stale:
                    after_tap = self.clock() - self.tapped_at < TAP_FOCUS_FOR
                    self.changed.wait(TAP_FOCUS_EVERY if after_tap else FOCUS_EVERY)
                if not self.pages:
                    self.reader = None
                    return
                tapped, taps, switches = self.taps != taps or self.stale, self.taps, self.switches
                self.stale = False
                pages, states = dict(self.pages), dict(self.states)
            now = self.clock()
            try:
                if tapped or now >= next_state:
                    next_state = now + STATE_EVERY
                    # Streams that show the same page share one read of it.
                    read = {page: snapshot(self.deck, page) for page in set(pages.values())}
                    states = {key: read[page] for key, page in pages.items()}
                else:
                    wanted = {key: page.focus_details() for key, page in pages.items()}
                    details = sorted(set().union(*wanted.values()))
                    if details:
                        # A route in front that leads to no button of a page matches nothing on its phone.
                        focus = self.deck.focus_routes(details)
                        states = {key: {**state, "focus": focus} if wanted[key] else state
                                  for key, state in states.items()}
            except Exception:
                traceback.print_exc()  # The companion's log keeps it. The streams keep their last state.
            with self.changed:
                for key, state in states.items():
                    if key in self.states:
                        self.states[key] = state
                self.passes += 1
                self.changed.notify_all()


def serve(deck, subscription, version, write, alive, clock=time.monotonic):
    """Write the Mac's version with the full state, then each change the streams' reader finds, until alive() is
    false or write raises. A stream with nothing new writes an empty object every HEARTBEAT_EVERY seconds."""
    streams = deck.streams
    events = streams.events()
    last = snapshot(deck, subscription)
    write({"macVersion": version, **last})
    written_at = clock()
    key, seen = streams.watch(subscription, last, events)
    try:
        while True:
            seen, new = streams.next(key, seen, max(0.0, HEARTBEAT_EVERY - (clock() - written_at)))
            if not alive():
                return
            delta = changes(last, new)
            if delta or clock() - written_at >= HEARTBEAT_EVERY:
                write(delta)
                written_at = clock()
            last = new
    finally:
        streams.unwatch(key)
