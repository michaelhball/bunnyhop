// An app's windows: listed and brought forward, through the browser's dictionary or accessibility.
const axWindows = new Map();

function windowList(owner) {
    if (scriptedTabs(owner.bundle)) {
        const browser = browserEvents(owner.pid, owner.bundle);
        // The bridge keeps the given name and tab addresses to find the window again after the browser restarts.
        return browser.windowIDs().map(id => {
            const urls = browser.urls(id), given = browser.givenName(id);
            // The tab count and the window's given name help a person tell windows apart.
            return {id: "browser_" + owner.instance + "_" + id, name: browser.name(id) || "Untitled window",
                    detail: [given, tabCount(urls.length)].filter(Boolean).join(" · "),
                    given, addresses: [...new Set(urls.map(addressHash))]};
        });
    }
    if (!$.AXIsProcessTrusted()) {
        throw Error("To choose individual windows, allow the app running the Mac bridge in System Settings → Privacy & Security → Accessibility, then reopen the picker. You can already pin the whole app.");
    }
    const element = axApp(owner.pid, 1);
    const result = Ref();
    const status = Number($.AXUIElementCopyAttributeValue(element, $("AXWindows"), result));
    if (status === -25212 || status === -25205) return []; // No value or unsupported.
    if (status !== 0) throw Error("This app could not provide its windows.");
    const windows = result[0];
    const previous = axWindows.get(owner.instance) || [];
    const current = [];
    for (let i = 0; i < windows.count; i++) {
        const window = windows.objectAtIndex(i);
        const known = previous.find(entry => $.CFEqual(entry.window, window));
        const id = known ? known.id : "ax_" + text($.NSUUID.UUID.UUIDString);
        current.push({id, window, name: text(readAX(window, "AXTitle")) || "Untitled window"});
    }
    axWindows.set(owner.instance, current);
    return current.map(({id, name}) => ({id, name}));
}

// After the app or the bridge restarts, a window button's ID is unknown. The one window with the title the button's
// window had takes over that ID, so the button and its outline follow it.
function adoptTitledWindow(owner, target, title) {
    if (!title || !$.AXIsProcessTrusted()) return null;
    const windows = readAX(axApp(owner.pid, 1), "AXWindows");
    if (!windows) return null;
    const matches = [];
    for (let i = 0; i < windows.count; i++) {
        const window = windows.objectAtIndex(i);
        if (text(readAX(window, "AXTitle")) === title) matches.push(window);
    }
    if (matches.length !== 1) return null;
    const entry = {id: target, window: matches[0], name: title};
    axWindows.set(owner.instance, [entry, ...(axWindows.get(owner.instance) || []).filter(item => item.id !== target)]);
    return entry;
}

function focusWindow(owner, target, remembered) {
    if (scriptedTabs(owner.bundle)) {
        const browser = browserEvents(owner.pid, owner.bundle), windows = browser.windowIDs();
        const safari = /^tab_([0-9]+_[0-9.]+)_s([0-9]+)-([0-9]+)-([0-9a-f]{8})$/.exec(target);
        // A Safari tab button holds its own address and position, so it also works after Safari restarts.
        if (owner.bundle === SAFARI && safari) {
            return focusSafariTab(owner, browser, windows, safari, safari[1] === owner.instance);
        }
        const match = /^(browser|tab)_([0-9]+_[0-9.]+)_([0-9]+)$/.exec(target);
        if (match && match[2] === owner.instance) {
            const id = match[3];
            if (match[1] === "browser" && windows.includes(id)) return raiseBrowserWindow(owner, browser, id);
            if (match[1] === "tab" && owner.bundle !== SAFARI) {
                for (const w of windows) {
                    const index = browser.tabIDs(w).indexOf(id);
                    if (index < 0) continue;
                    browser.select(w, index + 1);
                    if (browser.active(w) !== id) throw Error("The tab moved. Try the button again.");
                    return raiseBrowserWindow(owner, browser, w, id);
                }
            }
        }
        if (remembered && focusRemembered(owner, browser, windows, remembered)) return;
        throw missing(target.startsWith("tab_") ? "This browser tab is no longer open."
                                               : "This browser window has closed.");
    }
    let entry = (axWindows.get(owner.instance) || []).find(item => item.id === target);
    if ((!entry || !readAX(entry.window, "AXRole")) && remembered && remembered.kind === "titled")
        entry = adoptTitledWindow(owner, target, remembered.title);
    if (!entry || !readAX(entry.window, "AXRole"))
        throw missing("This window has closed.");
    const minimized = readAX(entry.window, "AXMinimized");
    if (minimized && ObjC.unwrap(minimized)) {
        if (Number($.AXUIElementSetAttributeValue(entry.window, $("AXMinimized"), $.kCFBooleanFalse)) !== 0)
            throw Error("This app could not restore its minimized window.");
    }
    activate(owner);
    if (Number($.AXUIElementPerformAction(entry.window, $("AXRaise"))) !== 0)
        throw Error("This app does not allow macOS to raise that window.");
}
