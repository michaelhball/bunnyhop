const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

function fixture(bundle, dictionary = "") {
    // Model the public AX and browser APIs at their boundary, including two
    // windows with identical titles and a title change after discovery.
    const windows = [1, 2].map(n => ({number: n, title: "Untitled", alive: true, tabs: [n * 10, n * 10 + 1], active: n * 10}));
    const owner = {
        bundleIdentifier: bundle, localizedName: "Demo", launchDate: {timeIntervalSince1970: 123},
        processIdentifier: 42, activationPolicy: "0", isTerminated: false,
        activateWithOptions: () => true
    };
    let focused = 0, serial = 0, trusted = true, foreground = 42;
    const running = [owner];
    const array = entries => ({count: entries.length, objectAtIndex: i => entries[i]});
    const $ = Object.assign(x => x, {
        CFRunLoopRunInMode() {},
        NSRunningApplication: {runningApplicationsWithBundleIdentifier: id =>
            array(running.filter(app => app.bundleIdentifier === id))},
        NSWorkspace: {sharedWorkspace: {get runningApplications() { return array(running); },
            get frontmostApplication() { return {processIdentifier: foreground}; },
            URLForApplicationWithBundleIdentifier: () => ({path: dictionary ? "/Applications/Demo.app" : null})}},
        NSFileManager: {defaultManager: {contentsOfDirectoryAtPathError: folder =>
            folder === "/Applications/Demo.app/Contents/Resources" ? ["Info.plist", "scripting.sdef"] : null}},
        NSString: {stringWithContentsOfFileEncodingError: file =>
            file === "/Applications/Demo.app/Contents/Resources/scripting.sdef" ? dictionary : null},
        AXIsProcessTrusted: () => trusted, AXUIElementCreateApplication: () => owner,
        AXUIElementSetMessagingTimeout: () => 0, CFEqual: (a, b) => a === b,
        AXUIElementCopyAttributeValue: (element, key, out) => {
            if (element.alive === false) return -25202;
            out[0] = ({AXWindows: array(windows.filter(w => w.alive)), AXRole: "AXWindow",
                AXTitle: element.title, AXMinimized: false})[key];
            return 0;
        },
        AXUIElementPerformAction: w => { focused = w.number; return 0; },
        NSUUID: {get UUID() { return {UUIDString: String(++serial)}; }}
    });
    const get = id => windows.find(w => String(w.number) === id && w.alive);
    const browser = {
        windowIDs: () => windows.filter(w => w.alive).map(w => String(w.number)),
        tabIDs: id => get(id).tabs.map(String), titles: id => get(id).tabs.map(() => "Same title"),
        name: id => get(id).title, active: id => String(get(id).active),
        select: (id, index) => { get(id).active = get(id).tabs[index - 1]; },
        minimized: () => false, raise: id => { focused = Number(id); }, front: () => String(focused),
        // Safari exposes each tab's address and position, but no tab ID.
        urls: id => get(id).tabs.map(n => (get(id).pages || {})[n] || "https://example.com/" + n),
        current: id => get(id).tabs.indexOf(get(id).active) + 1,
        show: (id, index) => { get(id).active = get(id).tabs[index - 1]; },
        givenName: id => get(id).given || "",
        activeURL: id => browser.urls(id)[get(id).tabs.indexOf(get(id).active)]
    };
    const env = vm.createContext({ObjC: {import() {}, unwrap: v => v}, $, Ref: () => ({})});
    for (const file of ["../mac_apps.js", "../serve.js"]) vm.runInContext(fs.readFileSync(path.join(__dirname, file), "utf8"), env);
    env.browserEvents = () => browser;
    return {windows, leaveApp: () => { foreground = 99; }, quit: () => { owner.isTerminated = true; },
            duplicate: () => running.push({...owner, processIdentifier: 43}),
            // The browser quits and starts again: a new process, which restores the same windows and tabs.
            restart: () => { owner.processIdentifier = 77; owner.launchDate = {timeIntervalSince1970: 456}; foreground = 77; },
            request: env.handleRequest,
            call: (op, window) => env.handleRequest({op, window, app: bundle}),
            focused: () => focused, denyAX: () => { trusted = false; }};
}

for (const bundle of ["org.example.notes", "com.brave.Browser"]) {
    test(bundle + " selects by identity across duplicate titles, renames and closure", () => {
        const f = fixture(bundle);
        const initial = f.call("windows").items;
        assert.notEqual(initial[0].id, initial[1].id);
        f.windows[1].title = "Renamed";
        const next = f.call("windows").items;
        assert.equal(next[1].id, initial[1].id);
        f.call("focus", initial[1].id);
        assert.equal(f.focused(), 2);
        f.windows[1].alive = false;
        assert.throws(() => f.call("focus", initial[1].id));
    });
}
test("browser tabs follow an ID across moves and reject a same-title replacement", () => {
    const bundle = "com.brave.Browser";
    const f = fixture(bundle);
    const list = f.call("browserTabs").items;
    assert.equal(list.length, 4);
    assert.equal(list[1].name, list[3].name);
    assert.notEqual(list[1].id, list[3].id);
    const pin = list[1].id;
    f.windows[0].tabs.pop();
    f.windows[1].tabs.unshift(11);
    f.call("focus", pin);
    assert.equal(f.focused(), 2);
    const observe = () => Array.from(f.request({op: "currentFocus", details: [bundle]}).routes);
    assert.deepEqual(observe().filter(route => route.startsWith("/apps/" + bundle)), ["/apps/" + bundle + "/" + pin,
        "/apps/" + bundle + "/browser_42_123.000_2", "/apps/" + bundle]);
    f.duplicate(); // Keep a specific tab pin working when a second browser process starts.
    f.call("focus", pin);
    assert.ok(observe().includes("/apps/" + bundle + "/" + pin));
    assert.ok(!observe().includes("/apps/" + bundle));
    f.windows[1].active = 21; // Manual switch on the Mac.
    assert.ok(observe().includes("/apps/" + bundle + "/" + list[3].id));
    f.leaveApp();
    assert.deepEqual(observe(), []);
    f.windows[1].tabs[0] = 100;
    assert.throws(() => f.call("focus", pin), /no longer open/);
    assert.equal(f.windows[1].active, 21);
});

test("Brave tab and window buttons find their tab and window again after a restart", () => {
    const bundle = "com.brave.Browser";
    const f = fixture(bundle);
    const tabs = f.call("browserTabs").items, windows = f.call("windows").items;
    assert.deepEqual([tabs[3].address.length, tabs[3].position], [8, 2]);
    const remembered = item => item.address ? {kind: "tab", address: item.address, position: item.position}
                                            : {kind: "window", given: item.given, addresses: item.addresses};
    const focus = item => f.request({op: "focus", app: bundle, window: item.id, remembered: remembered(item)});
    f.windows[1].tabs[1] = 77; // Tab 21 closes, and the same page opens again in a new tab.
    f.windows[1].pages = {77: "https://example.com/21"};
    focus(tabs[3]);
    assert.deepEqual([f.focused(), f.windows[1].active], [2, 77]);
    f.restart();
    focus(tabs[0]);
    assert.deepEqual([f.focused(), f.windows[0].active], [1, 10]);
    // Without its remembered details, an old button still reports that its tab is gone.
    assert.throws(() => f.call("focus", tabs[0].id), error => error.missing && /no longer open/.test(error.message));
    focus(windows[1]);
    assert.equal(f.focused(), 2);
    f.windows[0].given = "Research";
    const named = f.call("windows").items[0];
    f.windows.reverse(); // Window IDs and order change, and the tabs change, but the given name stays.
    f.windows[1].tabs = [5];
    focus(named);
    assert.equal(f.focused(), 1);
    // Two windows that share the same number of a window's tabs are ambiguous.
    f.windows[0].tabs = [10, 20];
    f.windows[1].tabs = [11, 21];
    assert.throws(() => focus({...windows[0], given: ""}), /window has closed/);
});

test("the tab picker groups tabs under their window, and the window picker counts each window's tabs", () => {
    const f = fixture("com.brave.Browser");
    f.windows[1].given = "Research";
    const tabs = f.call("browserTabs").items;
    assert.deepEqual(Array.from(tabs, tab => [tab.window, tab.windowID]), [
        ["Window 1 · Same title · 2 tabs", "1"], ["Window 1 · Same title · 2 tabs", "1"],
        ["Window 2 · Research · 2 tabs", "2"], ["Window 2 · Research · 2 tabs", "2"]]);
    f.windows[0].tabs = [10];
    assert.deepEqual(Array.from(f.call("windows").items, window => window.detail), ["1 tab", "Research · 2 tabs"]);
});

test("another app's window button finds the one window with its title after a restart", () => {
    const old = fixture("org.example.notes").call("windows").items[1];
    const f = fixture("org.example.notes"); // The bridge restarted, so window IDs are unknown.
    const focus = () => f.request({op: "focus", app: "org.example.notes", window: old.id,
                                   remembered: {kind: "titled", title: "Drafts"}});
    assert.throws(focus, error => error.missing);
    f.windows[1].title = "Drafts";
    focus();
    assert.equal(f.focused(), 2);
    f.windows[0].title = "Drafts";
    focus(); // The window took over the button's ID, so a second window with the same title changes nothing.
    assert.equal(f.focused(), 2);
});

test("a same-title replacement in the same Brave process needs its own pin", () => {
    const f = fixture("com.brave.Browser");
    const old = f.call("windows").items[1];
    f.call("focus", old.id);
    f.windows[1].alive = false;
    f.windows.push({number: 3, title: old.name, alive: true, tabs: [30], active: 30});

    const replacement = f.call("windows").items[1];
    assert.equal(replacement.name, old.name);
    assert.notEqual(replacement.id, old.id);
    assert.throws(() => f.call("focus", old.id), /window has closed/);
    f.call("focus", replacement.id);
    assert.equal(f.focused(), 3);
});
test("whole-app activation works without Accessibility permission", () => {
    const f = fixture("org.example.notes");
    f.denyAX();
    assert.throws(() => f.call("windows"), /Accessibility/);
    f.call("focus");
});
test("a bundle pin stays ambiguous while two regular instances are running", () => {
    const f = fixture("org.example.notes");
    f.duplicate();
    const apps = f.call("apps").items;
    assert.equal(apps.length, 2);
    assert.notEqual(apps[0].id, apps[1].id);
    assert.throws(() => f.call("focus"), /app is closed/);
    f.request({op: "focus", app: apps[1].id});
});
test("any browser whose scripting dictionary has Chromium tabs offers tab buttons", () => {
    const chromium = fixture("org.chromium.Chromium", '<class name="tab" code="CrTb">');
    assert.equal(chromium.call("apps").items[0].browserTabs, true);
    assert.equal(chromium.call("browserTabs").items.length, 4);
    const other = fixture("org.example.Reader", '<class name="document" code="docu">');
    assert.equal(other.call("apps").items[0].browserTabs, undefined);
    assert.throws(() => other.call("browserTabs"), /does not support browser tab buttons/);
});

test("Safari tabs follow their address across moves and keep their position after navigation", () => {
    const bundle = "com.apple.Safari";
    const f = fixture(bundle);
    assert.equal(f.call("apps").items[0].browserTabs, true);
    const list = f.call("browserTabs").items;
    assert.equal(list.length, 4);
    assert.match(list[1].id, /^tab_42_123\.000_s1-2-[0-9a-f]{8}$/);
    const pin = list[1].id;
    const observe = () => Array.from(f.request({op: "currentFocus", details: [bundle]}).routes);
    f.windows[0].tabs.reverse(); // The pinned tab moves to the first position.
    f.call("focus", pin);
    assert.deepEqual([f.windows[0].active, f.focused()], [11, 1]);
    assert.ok(observe().includes("/apps/" + bundle + "/browser_42_123.000_1"));
    f.windows[0].tabs.reverse();
    f.call("focus", list[0].id);
    f.call("focus", pin);
    assert.ok(observe().includes("/apps/" + bundle + "/" + pin));
    f.windows[0].pages = {11: "https://example.com/elsewhere"}; // The pinned tab navigates.
    f.call("focus", list[0].id);
    f.call("focus", pin);
    assert.equal(f.windows[0].active, 11);
    assert.ok(!observe().includes("/apps/" + bundle + "/" + pin));
    f.windows[0].alive = false;
    assert.throws(() => f.call("focus", pin), /no longer open/);
    f.windows[0].alive = true;
    f.windows[0].pages = {};
    f.windows[0].tabs = [11, 10];
    f.restart(); // Safari restores the tab. Its address still finds it, though window IDs now mean nothing.
    f.call("focus", pin);
    assert.deepEqual([f.windows[0].active, f.focused()], [11, 1]);
});

test("the open-app list refreshes after quit and an existing pin reports closure", () => {
    const f = fixture("com.google.Chrome");
    const window = f.call("windows").items[0].id;
    assert.equal(f.call("apps").items.length, 1);
    f.quit();
    assert.equal(f.call("apps").items.length, 0);
    for (const target of [undefined, window]) assert.throws(() => f.call("focus", target), /app is closed/);
    assert.equal(f.focused(), 0);
});

test("a native chat link is addressed to the live PID and accepts an empty success reply", () => {
    let received, activated = false;
    const descriptor = {
        descriptorWithProcessIdentifier(pid) { assert.equal(pid, 42); return pid; },
        descriptorWithString: s => s,
        appleEventWithEventClassEventIDTargetDescriptorReturnIDTransactionID(cls, id, pid) {
            assert.deepEqual([cls, id, pid], [0x4755524c, 0x4755524c, 42]);
            return {setParamDescriptorForKeyword(link) { received = link; },
                sendEventWithOptionsTimeoutError() {
                    return {descriptorType: 0x61657674, paramDescriptorForKeyword: () => ({})};
                }};
        }
    };
    const $ = Object.assign(s => s, {NSAppleEventDescriptor: descriptor});
    const env = vm.createContext({ObjC: {import() {}}, $});
    for (const file of ["../mac_apps.js", "../serve.js"]) vm.runInContext(fs.readFileSync(path.join(__dirname, file), "utf8"), env);
    const link = "codex://threads/12345678-1234-1234-1234-123456789abc";
    env.openChat({pid: 42, app: {activateWithOptions() { activated = true; return true; }}}, link);
    assert.equal(received, link);
    assert.equal(activated, true);
});
test("Slack picks its To-dos control and obtains channel IDs from the workspace URL", () => {
    const todo = {AXRole: "AXRadioButton", AXTitle: "To-dos"};
    const link = {AXRole: "AXWebArea", AXURL: {absoluteString: "https://app.slack.com/client/T123/C456"}};
    const window = {AXRole: "AXWindow", AXTitle: "build (Channel)", AXChildren: [link, todo]};
    const app = {AXFocusedWindow: window};
    let selected;
    const $ = Object.assign(x => x, {
        AXIsProcessTrusted: () => true, AXUIElementCreateApplication: () => app, AXUIElementSetMessagingTimeout() {},
        AXUIElementCopyAttributeValue(node, name, out) {
            assert.ok(!node.ref, "AX calls require native objects");
            let value = node[name];
            if (value === undefined) return -25212;
            if (Array.isArray(value)) { const list = value; value = {count: list.length, objectAtIndex: i => list[i]}; }
            out[0] = {ref: value};
            return 0;
        },
        AXUIElementPerformAction(node, action) { assert.equal(action, "AXPress"); selected = node; return 0; }
    });
    const env = vm.createContext({ObjC: {import() {}, unwrap: v => v, castRefToObject: v => v.ref}, $, Ref: () => ({})});
    for (const file of ["../mac_apps.js", "../serve.js"]) vm.runInContext(fs.readFileSync(path.join(__dirname, file), "utf8"), env);
    const owner = {pid: 42, app: {activateWithOptions: () => true}};
    assert.equal(env.slackNavigation(owner, "location").url, "slack://channel?team=T123&id=C456");
    env.slackNavigation(owner, "todos");
    assert.equal(selected, todo);
});

test("Slack selects the named Activity view and enables Unreads without toggling it off on repeat", () => {
    const node = (role, title, value, children = []) => ({AXRole: role, AXTitle: title, AXValue: value, AXChildren: children});
    const activity = node("AXRadioButton", "Activity", 0);
    const all = node("AXRadioButton", "All, 2 unread", 1), threads = node("AXRadioButton", "Threads", 0);
    const tabs = node("AXTabGroup", "Activity", null, [all, threads]);
    const filters = [all, threads].map(() => node("AXCheckBox", "Filter unread messages", 0));
    const bars = ["All", "Threads"].map((title, i) => node("AXToolbar", title, null, [filters[i]]));
    const decoy = node("AXList", "", null, [node("AXRadioButton", "Threads", 0), node("AXCheckBox", "Filter unread messages", 0)]);
    const window = node("AXWindow", "", null, [decoy, activity]);
    const app = {AXFocusedWindow: window};
    const presses = [];
    let pending = null, now = 0;
    const owner = {pid: 42, app: {activateWithOptions() { return true; }}};
    const $ = Object.assign(x => x, {
        AXIsProcessTrusted: () => true, AXUIElementCreateApplication: () => app, AXUIElementSetMessagingTimeout() {},
        NSWorkspace: {sharedWorkspace: {frontmostApplication: {processIdentifier: 42}}},
        CFRunLoopRunInMode() {}, kCFRunLoopDefaultMode: "default",
        NSDate: {dateWithTimeIntervalSinceNow() {}},
        NSRunLoop: {currentRunLoop: {runUntilDate() { now += 45; if (pending) { pending(); pending = null; } }}},
        AXUIElementCopyAttributeValue(n, key, out) {
            let value = n[key];
            if (value == null) return -25212;
            if (Array.isArray(value)) { const list = value; value = {count: list.length, objectAtIndex: i => list[i]}; }
            out[0] = {ref: value}; return 0;
        },
        AXUIElementPerformAction(n, action) {
            assert.equal(action, "AXPress");
            presses.push(n);
            pending = () => {
                if (n === activity) { activity.AXValue = 1; window.AXChildren.push(tabs, bars[0]); }
                else if (n === all || n === threads) {
                    all.AXValue = Number(n === all); threads.AXValue = Number(n === threads);
                    window.AXChildren = [decoy, activity, tabs, bars[threads.AXValue]];
                } else { assert.ok(filters.includes(n)); n.AXValue = 1 - n.AXValue; }
            };
            return 0;
        }
    });
    const env = vm.createContext({ObjC: {import() {}, unwrap: v => v, castRefToObject: v => v.ref}, $, Ref: () => ({}), Date: {now: () => now}});
    for (const file of ["../mac_apps.js", "../serve.js"]) vm.runInContext(fs.readFileSync(path.join(__dirname, file), "utf8"), env);
    assert.equal(env.slackView(window), null);
    env.slackNavigation(owner, "unread-threads");
    // The outline check names the view, ignoring the Threads tab and filter inside a message list.
    assert.equal(env.slackView(window), "unread-threads");
    env.slackNavigation(owner, "unread-threads");
    assert.deepEqual(presses, [activity, threads, filters[1]]);
    env.slackNavigation(owner, "unread-activity");
    assert.deepEqual(presses.slice(3), [all, filters[0]]);
    assert.equal(env.slackView(window), "unread-activity");
    filters[0].AXValue = 0;
    assert.equal(env.slackView(window), null);
    filters[0].AXValue = 1;
    activity.AXValue = 0;
    const todos = node("AXRadioButton", "To-dos", 1);
    window.AXChildren.push(todos);
    assert.equal(env.slackView(window), "todos");
    todos.AXValue = 0;
    assert.equal(env.slackView(window), null);
    window.AXChildren.pop();
    activity.AXValue = 1;
    delete filters[0].AXValue;
    filters[0].AXSelected = false;  // A checkbox with an unknown value must never be toggled.
    assert.throws(() => env.slackNavigation(owner, "unread-activity"), /unread filter is unavailable/);
    assert.equal(presses.length, 5);
    bars[0].AXChildren = [];
    assert.throws(() => env.slackNavigation(owner, "unread-activity"), /unread filter is unavailable/);
    assert.equal(presses.length, 5);
});
