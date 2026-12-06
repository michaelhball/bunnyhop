// Invoked by the local bridge through JavaScript for Automation.
ObjC.import("AppKit");
ObjC.import("CoreGraphics");
// Treat the retained CFArray as its toll-free bridged NSArray in JXA.
ObjC.bindFunction("CGWindowListCopyWindowInfo", ["id", ["uint32", "uint32"]]);

function frontTerminal(pid, windowId) {
    const snapshot = $.CGWindowListCopyWindowInfo(1, 0);
    try {
        const rows = ObjC.deepUnwrap(snapshot);
        const front = rows.find(row => row.kCGWindowOwnerPID === pid && row.kCGWindowLayer === 0);
        return front && front.kCGWindowNumber === windowId;
    } finally {
        $.CFRelease(snapshot);
    }
}

function focusSession(app, owner, window, tab, session, id) {
    const windowId = Number(window.id()), pid = Number(owner.processIdentifier);
    const tty = session.tty();
    // Activating last can raise another iTerm window on the current Space.
    if (!app.frontmost()) app.activate();
    if (window.miniaturized()) window.miniaturized = false;
    tab.select();
    session.select();
    window.select();
    const focused = () => app.frontmost() && frontTerminal(pid, windowId) && app.currentWindow.currentSession.id() === id;
    if (focused()) return tty;

    // iTerm's session reveal handles windows on a different macOS Desktop.
    const term = session.variable({named: "session.termid"});
    const prefix = /^w\d+t\d+p\d+[.:]/.exec(term || "");
    if (prefix && term.slice(prefix[0].length) === id) {
        const url = "iterm2:reveal?sessionid=" + prefix[0].slice(0, -1) + ":" + id;
        const task = $.NSTask.alloc.init;
        task.launchPath = "/usr/bin/open";
        task.arguments = ["-b", "com.googlecode.iterm2", url];
        task.launch;
        task.waitUntilExit;
    }
    for (let i = 0; i < 30; i++) {
        delay(0.035);
        if (focused()) return tty;
    }
    throw Error("macOS couldn’t bring that iTerm window forward. Try the button again.");
}

function accessTab(argv) {
    const app = Application("com.googlecode.iterm2");
    if (!app.running()) throw Error("Open iTerm and try again.");
    const owner = $.NSRunningApplication.runningApplicationsWithBundleIdentifier("com.googlecode.iterm2").firstObject;
    if (owner && app.frontmost()) {
        const current = app.currentWindow;
        const session = current.currentSession;
        if (session.id() === argv[0] && frontTerminal(Number(owner.processIdentifier), Number(current.id()))) return session.tty();
    }
    if (argv.length === 3 && argv[1] !== null) {
        let cached;
        try {
            const window = app.windows.byId(Number(argv[1]));
            const tab = window.tabs[Number(argv[2])];
            const session = tab.currentSession();
            if (session.id() === argv[0]) {
                cached = {window, tab, session};
            }
        } catch (_) { /* A tab may have moved. Resolve its stable ID below. */ }
        if (cached) return focusSession(app, owner, cached.window, cached.tab, cached.session, argv[0]);
    }
    // Search every session of every tab, so a pinned session that moved or was split keeps its identity.
    const windows = app.windows();
    for (let w = 0; w < windows.length; w++) {
        const window = windows[w];
        const entries = window.tabs();
        for (let t = 0; t < entries.length; t++) {
            for (const session of entries[t].sessions()) {
                const id = session.id();
                if (id !== argv[0]) continue;
                // Re-resolve the window by ID before its z-order changes.
                const stable = app.windows.byId(Number(window.id()));
                return focusSession(app, owner, stable, stable.tabs[t], stable.tabs[t].sessions.byId(id), id);
            }
        }
    }
    throw missing("That iTerm tab has closed.");
}

// List each tab's front session: its ID, terminal, name, the title a person gave the tab, and its place. One
// message to iTerm reads each property across all tabs. Only a tab's own title takes one message per tab.
function listTabs() {
    const app = Application("com.googlecode.iterm2");
    if (!app.running()) throw Error("Open iTerm and try again.");
    const front = app.windows.tabs.currentSession;
    const windowIds = app.windows.id(), ids = front.id(), ttys = front.tty(), names = front.name();
    if (ids.length !== windowIds.length || ttys.length !== ids.length || names.length !== ids.length ||
        ids.some((tabs, w) => ttys[w].length !== tabs.length || names[w].length !== tabs.length)) {
        throw Error("iTerm's tabs changed while loading. Try again.");
    }
    const tabs = [];
    windowIds.forEach((windowId, w) => ids[w].forEach((id, t) => {
        // A title the person set on the tab stays the same when iTerm restores the tab after a restart.
        const title = app.windows.byId(windowId).tabs[t].currentSession().variable({named: "tab.titleOverride"});
        tabs.push({id, tty: ttys[w][t], name: names[w][t], title: typeof title === "string" ? title : "",
                   windowId, tabIndex: t, location: "Window " + (w + 1) + " · Tab " + (t + 1)});
    }));
    return tabs;
}

// Read iTerm's own session status for the requested sessions. Coding agents such as Claude Code and Codex set it:
// working, waiting, done, error, background, or idle. Sessions without a status are left out. Each session is read
// at its last known window and tab, which takes one message to iTerm. Sessions that moved are found by listing all.
function sessionStatuses(places) {
    const app = Application("com.googlecode.iterm2");
    if (!app.running()) return {};
    const statuses = {}, moved = new Set();
    const read = (windowId, tab, id) => {
        const status = app.windows.byId(windowId).tabs[tab].sessions.byId(id).variable({named: "status"});
        if (typeof status === "string" && status) statuses[id] = status;
    };
    for (const [id, windowId, tab] of places) {
        try { read(windowId, tab, id); } catch (_) { moved.add(id); }
    }
    if (!moved.size) return statuses;
    const windows = app.windows.id();
    app.windows.tabs.sessions.id().forEach((tabs, w) => tabs.forEach((sessions, t) => sessions.forEach(id => {
        if (!moved.has(id)) return;
        try { read(windows[w], t, id); } catch (_) { /* The tab closed while it was read. */ }
    })));
    return statuses;
}

function handleRequest(request) {
    if (request && request.op === "statuses") return {statuses: sessionStatuses(request.places)};
    if (request && request.op === "tabs") return {tabs: listTabs()};
    return {tty: accessTab(request)};
}
