// Browser windows and tabs, read and shown through each browser's scripting dictionary.
// Browsers whose scripting dictionary has Chromium's tab element support tab buttons: Chrome, Brave, Edge,
// Chromium, Vivaldi, and their beta builds. The common ones skip reading the dictionary.
const knownBrowsers = new Set(["com.brave.Browser", "com.google.Chrome", "com.microsoft.edgemac"]);
const scriptedBrowsers = new Map();
function chromiumTabs(bundle) {
    if (knownBrowsers.has(bundle)) return true;
    if (!scriptedBrowsers.has(bundle)) {
        let found = false;
        try {
            const app = $.NSWorkspace.sharedWorkspace.URLForApplicationWithBundleIdentifier(bundle);
            const folder = app && text(app.path) ? text(app.path) + "/Contents/Resources" : "";
            const names = folder ? ObjC.unwrap($.NSFileManager.defaultManager.contentsOfDirectoryAtPathError(folder, null)) : [];
            found = (names || []).map(text).filter(name => name.endsWith(".sdef")).some(name => text(
                $.NSString.stringWithContentsOfFileEncodingError(folder + "/" + name, $.NSUTF8StringEncoding, null)
            ).includes('code="CrTb"'));
        } catch (_) { /* An app without a readable scripting dictionary has no browser tabs. */ }
        scriptedBrowsers.set(bundle, found);
    }
    return scriptedBrowsers.get(bundle);
}
// Safari's tabs have no IDs. A Safari tab button names its window, its position and a hash of its address.
const SAFARI = "com.apple.Safari";
const scriptedTabs = bundle => bundle === SAFARI || chromiumTabs(bundle);
function addressHash(url) {
    let hash = 0x811c9dc5;  // 32-bit FNV-1a
    for (const c of url || "") hash = Math.imul(hash ^ c.charCodeAt(0), 0x01000193) >>> 0;
    return hash.toString(16).padStart(8, "0");
}
const safariTabID = (windowID, index, url) => "s" + windowID + "-" + index + "-" + addressHash(url);
const tabCount = count => count + (count === 1 ? " tab" : " tabs");
// A heading for a window's tabs in the tab picker: its position, its given name or front tab's title, and its tab count.
const windowHeading = (index, name, count) => ["Window " + (index + 1), name, tabCount(count)].filter(Boolean).join(" · ");

// JXA's Application(pid) can resolve a different process with the same bundle
// identifier. Send Chromium's dictionary events to the exact running PID.
function fourCC(code) {
    return Array.from(code).reduce((n, c) => n * 256 + c.charCodeAt(0), 0);
}
function browserEvents(pid, bundle) {
    const ae = $.NSAppleEventDescriptor;
    const type = code => ae.descriptorWithTypeCode(fourCC(code));
    const direct = fourCC("----");
    function object(kind, form, selector, container) {
        const record = ae.recordDescriptor;
        record.setDescriptorForKeyword(type(kind), fourCC("want"));
        record.setDescriptorForKeyword(ae.descriptorWithEnumCode(fourCC(form)), fourCC("form"));
        record.setDescriptorForKeyword(selector, fourCC("seld"));
        record.setDescriptorForKeyword(container || ae.nullDescriptor, fourCC("from"));
        return record.coerceToDescriptorType(fourCC("obj "));
    }
    function send(command, target, value) {
        const event = ae.appleEventWithEventClassEventIDTargetDescriptorReturnIDTransactionID(
            fourCC("core"), fourCC(command), ae.descriptorWithProcessIdentifier(pid), -1, 0);
        event.setParamDescriptorForKeyword(target, direct);
        if (value) event.setParamDescriptorForKeyword(value, fourCC("data"));
        const reply = event.sendEventWithOptionsTimeoutError($.NSAppleEventSendWaitForReply, 2, null);
        if (!Number(reply.descriptorType) || Number(reply.paramDescriptorForKeyword(fourCC("errn")).int32Value)) {
            throw Error("The browser could not access that window or tab. Refresh and try again.");
        }
        return reply.paramDescriptorForKeyword(direct);
    }
    // Chromium's scripting dictionary uses an absolute ordinal for every element.
    const allOrdinal = ae.descriptorWithDescriptorTypeData(fourCC("abso"), type("all ").data);
    const all = (kind, container) => object(kind, "indx", allOrdinal, container);
    const window = id => object("cwin", "ID  ", ae.descriptorWithInt32(Number(id)));
    const property = (key, container) => object("prop", "prop", type(key), container);
    const get = (key, container) => send("getd", property(key, container));
    const set = (key, container, value) => send("setd", property(key, container), value);
    const string = descriptor => ObjC.unwrap(descriptor.stringValue);
    const list = descriptor => Array.from({length: Number(descriptor.numberOfItems)},
        (_, index) => string(descriptor.descriptorAtIndex(index + 1)));
    const windows = {
        windowIDs: () => list(get("ID  ", all("cwin"))),
        front: () => string(get("ID  ", object("cwin", "indx", ae.descriptorWithInt32(1)))),
        name: id => string(get("pnam", window(id))),
        minimized: id => Boolean(get("pmnd", window(id)).booleanValue),
        restore: id => set("pmnd", window(id), ae.descriptorWithBoolean(false)),
        raise: id => set("pidx", window(id), ae.descriptorWithInt32(1))
    };
    if (bundle === SAFARI) {
        const tab = (id, index) => object("bTab", "indx", ae.descriptorWithInt32(index), window(id));
        return Object.assign(windows, {
            givenName: () => "",
            urls: id => list(get("pURL", all("bTab", window(id)))).map(url => url || ""),
            activeURL: id => string(get("pURL", property("cTab", window(id)))) || "",
            titles: id => list(get("pnam", all("bTab", window(id)))),
            current: id => Number(get("pidx", property("cTab", window(id))).int32Value),
            show: (id, index) => set("cTab", window(id), tab(id, index))
        });
    }
    return Object.assign(windows, {
        tabIDs: id => list(get("ID  ", all("CrTb", window(id)))),
        titles: id => list(get("pnam", all("CrTb", window(id)))),
        urls: id => list(get("URL ", all("CrTb", window(id)))).map(url => url || ""),
        active: id => string(get("ID  ", property("acTa", window(id)))),
        activeURL: id => string(get("URL ", property("acTa", window(id)))) || "",
        // The name a person gave the window with Window › Name Window…, which the browser restores after a restart.
        givenName: id => string(get("GNam", window(id))) || "",
        select: (id, index) => set("acTI", window(id), ae.descriptorWithInt32(index))
    });
}

// One interface to Safari's and Chromium's tabs. A tab's key is Chromium's tab ID. Safari has no tab IDs, so a
// Safari tab's key names its window, its position, and a hash of its address.
function browserFor(owner) {
    const browser = browserEvents(owner.pid, owner.bundle), safari = owner.bundle === SAFARI;
    return Object.assign({}, browser, {
        safari,
        // Each tab of the window with its key, title, and address. A second read of the keys, or of Safari's
        // addresses, catches a tab that opened, closed, or moved meanwhile.
        tabs(windowID) {
            let keys, titles, urls, same;
            if (safari) {
                urls = browser.urls(windowID);
                titles = browser.titles(windowID);
                same = browser.urls(windowID).join("\n") === urls.join("\n");
                keys = urls.map((url, i) => safariTabID(windowID, i + 1, url));
            } else {
                keys = browser.tabIDs(windowID);
                titles = browser.titles(windowID);
                urls = browser.urls(windowID);
                same = browser.tabIDs(windowID).join("\n") === keys.join("\n");
            }
            if (!same || titles.length !== keys.length || urls.length !== keys.length)
                throw Error("The tabs changed while loading. Refresh and try again.");
            return keys.map((key, i) => ({key, title: titles[i], url: urls[i]}));
        },
        // The position of the window's active tab, counted from 1, among tabs read by tabs().
        activeIndex: (windowID, tabs) => safari ? browser.current(windowID)
                                                : tabs.findIndex(tab => tab.key === browser.active(windowID)) + 1,
        activeKey: (windowID, url) => safari ? safariTabID(windowID, browser.current(windowID), url)
                                             : browser.active(windowID),
        showTab: (windowID, index) => safari ? browser.show(windowID, index) : browser.select(windowID, index)
    });
}

function browserTabs(owner) {
    if (!scriptedTabs(owner.bundle)) throw Error("This app does not support browser tab buttons.");
    const items = [], browser = browserFor(owner);
    browser.windowIDs().forEach((windowID, index) => {
        const tabs = browser.tabs(windowID);
        const front = browser.givenName(windowID) || (tabs[browser.activeIndex(windowID, tabs) - 1] || {}).title;
        const heading = windowHeading(index, front, tabs.length);
        // The bridge keeps each tab's address and position to find it again after the browser restarts.
        tabs.forEach((tab, i) => items.push({
            id: "tab_" + owner.instance + "_" + tab.key, name: tab.title || "Untitled tab",
            location: "Window " + (index + 1) + " · Tab " + (i + 1), window: heading, windowID,
            address: addressHash(tab.url), position: i + 1}));
    });
    return items;
}

function raiseBrowserWindow(owner, browser, windowID, tabID) {
    activate(owner);
    if (browser.minimized(windowID)) browser.restore(windowID);
    browser.raise(windowID);
    for (let i = 0; i < 24; i++) {
        if (isFrontmost(owner) && browser.front() === windowID && (tabID === undefined || browser.active(windowID) === tabID)) return;
        delay(0.035);
    }
    throw Error("macOS couldn’t bring that browser destination forward. Try the button again.");
}

function focusSafariTab(owner, browser, windows, match, sameProcess) {
    const [windowID, index, hash] = [match[2], Number(match[3]), match[4]];
    // The pinned address wins, nearest the pinned position, first in the pinned window. A tab that has since
    // navigated elsewhere is found by its position alone. After Safari restarts its window IDs mean nothing, so
    // only the address counts.
    const pinned = sameProcess && windows.includes(windowID);
    const order = pinned ? [windowID, ...windows.filter(w => w !== windowID)] : windows;
    let target;
    for (const w of order) {
        const found = browser.urls(w).map((url, i) => addressHash(url) === hash ? i + 1 : 0).filter(Boolean);
        if (found.length) {
            target = {w, index: found.sort((a, b) => Math.abs(a - index) - Math.abs(b - index))[0]};
            break;
        }
    }
    if (!target && pinned && browser.urls(windowID).length >= index) target = {w: windowID, index};
    if (!target) throw missing("This Safari tab is no longer open.");
    browser.show(target.w, target.index);
    if (browser.current(target.w) !== target.index) throw Error("The tab moved. Try the button again.");
    return raiseBrowserWindow(owner, browser, target.w);
}

// Find a browser tab or window whose ID is gone, after the browser restarted or the tab was closed and opened again.
// A tab is found by its remembered address, nearest its remembered position. A window is found by the name a person
// gave it, or else as the one window holding at least half of its remembered tab addresses and more than any other.
function focusRemembered(owner, browser, windows, remembered) {
    if (remembered.kind === "tab") {
        let best;
        for (const w of windows) {
            browser.urls(w).forEach((url, i) => {
                const distance = Math.abs(i + 1 - remembered.position);
                if (addressHash(url) === remembered.address && (!best || distance < best.distance))
                    best = {w, index: i + 1, distance};
            });
        }
        if (!best) return false;
        browser.showTab(best.w, best.index);
        // A Chromium tab must stay the active one while its window comes forward.
        raiseBrowserWindow(owner, browser, best.w, browser.safari ? undefined : browser.active(best.w));
        return true;
    }
    if (remembered.given) {
        const named = windows.filter(w => browser.givenName(w) === remembered.given);
        if (named.length === 1) { raiseBrowserWindow(owner, browser, named[0]); return true; }
    }
    const wanted = new Set(remembered.addresses || []);
    if (!wanted.size) return false;
    const shared = windows.map(w => ({w, count: new Set(browser.urls(w).map(addressHash).filter(a => wanted.has(a))).size}))
        .sort((a, b) => b.count - a.count);
    if (!shared.length || shared[0].count * 2 < wanted.size || (shared[1] && shared[1].count === shared[0].count))
        return false;
    raiseBrowserWindow(owner, browser, shared[0].w);
    return true;
}
