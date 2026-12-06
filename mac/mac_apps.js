// Inputs are data from the paired remote. Only existing foreground applications
// and their own windows are eligible. No URLs, commands or paths are accepted.
ObjC.import("AppKit");
ObjC.import("ApplicationServices");

const axWindows = new Map();
const text = value => ObjC.unwrap(value) || "";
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
// Slack workspace and channel IDs in its web client's addresses.
const SLACK_TEAM = "T[A-Z0-9]{2,31}", SLACK_CHANNEL = "[CG][A-Z0-9]{2,31}";

const processStarts = new Map();
// App instances that were asked to expose their page to accessibility.
const pageExposed = new Set();
function launchStamp(app, pid) {
    const timestamp = Number(app.launchDate.timeIntervalSince1970);
    if (Number.isFinite(timestamp) && timestamp > 0) return timestamp.toFixed(3);
    // Launch Services can omit the date for a Chromium process started directly.
    // Cache the kernel's start time only while this NSRunningApplication is alive.
    const known = processStarts.get(pid);
    if (known && !known.app.isTerminated && known.app.isEqual(app)) return known.stamp;
    const task = $.NSTask.alloc.init, pipe = $.NSPipe.pipe;
    task.launchPath = "/bin/ps";
    task.arguments = ["-p", String(pid), "-o", "lstart="];
    task.environment = {LC_ALL: "C", TZ: "UTC"};
    task.standardOutput = pipe;
    task.launch;
    const raw = text($.NSString.alloc.initWithDataEncoding(pipe.fileHandleForReading.readDataToEndOfFile, 4));
    task.waitUntilExit;
    const start = Date.parse(raw.trim() + " GMT");
    if (task.terminationStatus !== 0 || !Number.isFinite(start)) return null;
    const stamp = (start / 1000).toFixed(3);
    processStarts.set(pid, {app, stamp});
    return stamp;
}

function runningApps(bundle) {
    // AppKit keeps this snapshot until the main run loop advances. Our worker
    // blocks on stdin between requests, so process pending events without waiting.
    $.CFRunLoopRunInMode($.kCFRunLoopDefaultMode, 0, false);
    const running = bundle ? $.NSRunningApplication.runningApplicationsWithBundleIdentifier($(bundle))
                           : $.NSWorkspace.sharedWorkspace.runningApplications;
    const apps = [];
    for (let i = 0; i < running.count; i++) {
        const app = running.objectAtIndex(i);
        if (Number(app.activationPolicy) !== 0 || app.isTerminated) continue;
        const pid = app.processIdentifier;
        const launch = launchStamp(app, pid);
        if (!launch) continue;
        const bundle = text(app.bundleIdentifier);
        apps.push({app, pid, launch, bundle, name: text(app.localizedName) || "Unnamed app"});
    }
    const counts = new Map();
    for (const app of apps) counts.set(app.bundle, (counts.get(app.bundle) || 0) + 1);
    for (const app of apps) {
        app.instance = app.pid + "_" + app.launch;
        app.id = app.bundle && counts.get(app.bundle) === 1 ? app.bundle : "process_" + app.instance;
    }
    return apps;
}

function readAX(element, key) {
    const result = Ref();
    const status = Number($.AXUIElementCopyAttributeValue(element, $(key), result));
    if (status !== 0) return null;
    return result[0];
}

// An accessibility attribute that holds an element or a list, as an object, or null.
function axObject(node, key) {
    const value = readAX(node, key);
    return value ? ObjC.castRefToObject(value) : null;
}

// An app's accessibility element. Each request to it gives up after timeout seconds.
function axApp(pid, timeout) {
    const app = $.AXUIElementCreateApplication(pid);
    $.AXUIElementSetMessagingTimeout(app, timeout);
    return app;
}

// Whether the app is in front. The run loop advances first, so the answer includes the latest switch.
function isFrontmost(owner) {
    $.CFRunLoopRunInMode($.kCFRunLoopDefaultMode, 0, false);
    return Number($.NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier) === Number(owner.pid);
}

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

function activate(owner) {
    if (!owner.app.activateWithOptions($.NSApplicationActivateIgnoringOtherApps))
        throw Error("macOS could not activate this app.");
}

function appIcon(owner, id) {
    const workspace = $.NSWorkspace.sharedWorkspace;
    const url = owner ? owner.app.bundleURL : workspace.URLForApplicationWithBundleIdentifier($(id));
    if (!text(url.path)) throw Error("This app’s icon is unavailable.");
    const icon = workspace.iconForFile(url.path);
    const size = 96;
    const bitmap = $.NSBitmapImageRep.alloc
        .initWithBitmapDataPlanesPixelsWidePixelsHighBitsPerSampleSamplesPerPixelHasAlphaIsPlanarColorSpaceNameBytesPerRowBitsPerPixel(
            null, size, size, 8, 4, true, false, $.NSDeviceRGBColorSpace, 0, 0);
    $.NSGraphicsContext.saveGraphicsState;
    try {
        $.NSGraphicsContext.setCurrentContext($.NSGraphicsContext.graphicsContextWithBitmapImageRep(bitmap));
        icon.drawInRectFromRectOperationFraction($.NSMakeRect(0, 0, size, size), $.NSZeroRect,
                                                $.NSCompositingOperationSourceOver, 1);
    } finally {
        $.NSGraphicsContext.restoreGraphicsState;
    }
    const png = bitmap.representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $({}));
    return {png: text(png.base64EncodedStringWithOptions(0))};
}

function openChat(owner, url) {
    // Address the existing process. Launch Services may otherwise start an app
    // that quit between discovery and delivery of its deep link.
    const ae = $.NSAppleEventDescriptor;
    const getURL = 0x4755524c; // 'GURL'
    const event = ae.appleEventWithEventClassEventIDTargetDescriptorReturnIDTransactionID(
        getURL, getURL, ae.descriptorWithProcessIdentifier(owner.pid), -1, 0);
    event.setParamDescriptorForKeyword(ae.descriptorWithString($(url)), 0x2d2d2d2d); // direct object
    const reply = event.sendEventWithOptionsTimeoutError($.NSAppleEventSendWaitForReply, 2, null);
    // JXA wraps a native nil in a truthy object, including absent error descriptors.
    if (!Number(reply.descriptorType) || Number(reply.paramDescriptorForKeyword(0x6572726e).int32Value)) {
        throw Error("Couldn’t open this chat. Check Automation permissions on your Mac.");
    }
    activate(owner);
}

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

function browserTabs(owner) {
    if (!scriptedTabs(owner.bundle)) throw Error("This app does not support browser tab buttons.");
    const items = [], browser = browserEvents(owner.pid, owner.bundle);
    browser.windowIDs().forEach((windowID, index) => {
        if (owner.bundle === SAFARI) {
            const urls = browser.urls(windowID), titles = browser.titles(windowID), confirmed = browser.urls(windowID);
            if (titles.length !== urls.length || confirmed.join("\n") !== urls.join("\n"))
                throw Error("The tabs changed while loading. Refresh and try again.");
            const window = windowHeading(index, titles[browser.current(windowID) - 1], urls.length);
            urls.forEach((url, i) => items.push(tabItem(safariTabID(windowID, i + 1, url), i, titles[i], url, window)));
            return;
        }
        const ids = browser.tabIDs(windowID), titles = browser.titles(windowID), urls = browser.urls(windowID);
        const confirmed = browser.tabIDs(windowID);
        if (titles.length !== ids.length || urls.length !== ids.length || confirmed.length !== ids.length ||
            !ids.every((id, i) => id === confirmed[i]))
            throw Error("The tabs changed while loading. Refresh and try again.");
        const window = windowHeading(index, browser.givenName(windowID) || titles[ids.indexOf(browser.active(windowID))],
                                     ids.length);
        ids.forEach((id, i) => items.push(tabItem(id, i, titles[i], urls[i], window)));

        // The bridge keeps each tab's address and position to find it again after the browser restarts.
        function tabItem(key, i, title, url, heading) {
            return {id: "tab_" + owner.instance + "_" + key, name: title || "Untitled tab",
                    location: "Window " + (index + 1) + " · Tab " + (i + 1), window: heading, windowID,
                    address: addressHash(url), position: i + 1};
        }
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
        if (owner.bundle === SAFARI) {
            browser.show(best.w, best.index);
            raiseBrowserWindow(owner, browser, best.w);
            return true;
        }
        browser.select(best.w, best.index);
        raiseBrowserWindow(owner, browser, best.w, browser.active(best.w));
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

let dictationTarget = null;

function sendTarget() {
    if (!$.AXIsProcessTrusted()) throw Error("Allow bunnyhop in Mac Accessibility settings to send dictation.");
    const preferences = $.NSUserDefaults.alloc.initWithSuiteName($("com.superduper.superwhisper"));
    const raw = preferences.stringForKey($("KeyboardShortcuts_sendDictation"));
    let binding;
    try { binding = JSON.parse(text(raw)); } catch (_) {}
    if (!binding || binding.carbonKeyCode !== 80 || binding.carbonModifiers !== 6912 ||
        binding.doubleTap || binding.tripleTap || (binding.mouseButtonNumbers || []).length ||
        (binding.modifierKeyCodes || []).some(key => ![59, 58, 56, 55].includes(key))) {
        throw Error("In Superwhisper → Shortcuts, set Send to Control–Option–Shift–Command–F19.");
    }
    $.CFRunLoopRunInMode($.kCFRunLoopDefaultMode, 0, false);
    const front = $.NSWorkspace.sharedWorkspace.frontmostApplication;
    const app = front.processIdentifier ? axApp(front.processIdentifier, 0.6) : null;
    const window = app && readAX(app, "AXFocusedWindow");
    const field = app && readAX(app, "AXFocusedUIElement");
    if (!window) throw Error("Focus the Mac window where you want to send your dictation.");
    return {window, field};
}

function dictationShortcut(op) {
    const current = sendTarget();
    if (op === "prepareSend") {
        dictationTarget = current;
        return {};
    }
    const original = dictationTarget;
    dictationTarget = null;
    if (!original || !$.CFEqual(original.window, current.window) ||
        (original.field && (!current.field || !$.CFEqual(original.field, current.field)))) {
        throw Error("The focused Mac window or field changed. Automatic Return was skipped.");
    }
    // Send is Superwhisper's native finish-and-submit command. It owns the paste and Return timing.
    const source = $.CGEventSourceCreate(1);
    const mods = [[59, 1 << 18], [58, 1 << 19], [56, 1 << 17], [55, 1 << 20]];
    let flags = 0;
    function post(key, down, modifier) {
        const event = $.CGEventCreateKeyboardEvent(source, key, down);
        if (modifier) $.CGEventSetType(event, 12); // kCGEventFlagsChanged
        $.CGEventSetFlags(event, flags);
        $.CGEventPost(0, event);
    }
    for (const [key, mask] of mods) { flags |= mask; post(key, true, true); }
    post(80, true, false);
    post(80, false, false);
    for (const [key, mask] of mods.reverse()) { flags &= ~mask; post(key, false, true); }
    return {};
}

// Slack's message bodies and lists are never needed to resolve a navigation control.
const slackContent = new Set(["AXTextArea", "AXTextField", "AXSecureTextField", "AXStaticText", "AXList",
    "AXTable", "AXRow", "AXCell", "AXOutline"]);
const slackTabRoles = ["AXRadioButton", "AXTab"];

function findSlackElement(root, roles, matches) {
    if (!root) return null;
    const queue = [root];
    for (let i = 0; i < queue.length && i < 1400; i++) {
        const node = queue[i], role = text(axObject(node, "AXRole"));
        if (slackContent.has(role)) continue;
        if (roles.includes(role) && matches(node)) return node;
        const children = axObject(node, "AXChildren");
        if (children) for (let j = 0; j < children.count && queue.length < 1800; j++) queue.push(children.objectAtIndex(j));
    }
    return null;
}

function slackLabel(node) {
    const title = text(axObject(node, "AXTitle")) || text(axObject(node, "AXDescription"));
    return title.replace(/,\s*\d[\d,]*\+? unread(?: (?:notifications?|messages?|items?))?$/i, "").trim();
}

function slackState(node) {
    const checked = axObject(node, "AXValue");
    const value = checked === null && text(axObject(node, "AXRole")) === "AXTab"
        ? axObject(node, "AXSelected") : checked;
    if (value === null) return null;
    const state = ObjC.unwrap(value);
    if (state === true || state === 1 || state === "1") return true;
    if (state === false || state === 0 || state === "0") return false;
    return null;
}

function slackUnread(owner, app, threads) {
    const deadline = Date.now() + 3000;
    function waitFor(find, error) {
        do {
            const result = find();
            if (result) return result;
            if (Date.now() >= deadline) break;
            $.NSRunLoop.currentRunLoop.runUntilDate($.NSDate.dateWithTimeIntervalSinceNow(0.04));
        } while (true);
        throw Error(error);
    }
    activate(owner);
    const window = waitFor(() => {
        if (!isFrontmost(owner)) return null;
        return axObject(app, "AXFocusedWindow") || axObject(app, "AXMainWindow");
    }, "Open a Slack workspace window first.");
    function select(find, error) {
        const node = waitFor(find, error);
        const selected = slackState(node);
        if (selected === true) return;
        if (selected !== false || Number($.AXUIElementPerformAction(node, $("AXPress"))) !== 0) throw Error(error);
        waitFor(() => {
            const current = find();
            return current && slackState(current) === true;
        }, error);
    }

    const named = (root, roles, label) => findSlackElement(root, roles, node => slackLabel(node) === label);
    select(() => named(window, slackTabRoles, "Activity"), "Show Activity in Slack’s sidebar, then try again.");
    const view = threads ? "Threads" : "All";
    select(() => named(named(window, ["AXTabGroup"], "Activity"), slackTabRoles, view),
        "Show the " + view + " tab in Slack Activity, then try again.");
    select(() => named(named(window, ["AXToolbar"], view), ["AXCheckBox", "AXSwitch"], "Filter unread messages"),
        "Slack’s unread filter is unavailable in this view.");
}

// Name the pinnable Slack view the window shows: unread threads, unread activity, or To-dos. These views read the
// same selected states that opening them confirms.
// Which saved view Slack shows: unread threads or unread activity with the unread filter on, or To-dos. One
// breadth-first walk of the window notes the first element of each kind the answer needs. A walk from the window
// meets a container's elements in the same order as a walk from the container, so each element is the one a search
// of its own container would find: the Threads and All tabs in the first Activity tab group, and each unread filter
// in the first toolbar named after its view.
function slackView(window) {
    if (!window) return null;
    const first = {};
    const queue = [[window, false, []]];
    for (let i = 0; i < queue.length && i < 1400; i++) {
        const [node, inGroup, toolbars] = queue[i], role = text(axObject(node, "AXRole"));
        if (slackContent.has(role)) continue;
        let group = inGroup, within = toolbars;
        const note = key => { if (!(key in first)) first[key] = node; return first[key] === node; };
        if (slackTabRoles.includes(role)) {
            const label = slackLabel(node);
            if (label === "Activity") note("activity");
            if (/^to[-‑ ]?dos$/i.test(label)) note("todos");
            if (inGroup && (label === "Threads" || label === "All")) note("tab " + label);
        } else if (role === "AXTabGroup") {
            if (slackLabel(node) === "Activity" && note("group")) group = true;
        } else if (role === "AXToolbar") {
            const label = slackLabel(node);
            if (note("toolbar " + label)) within = [...toolbars, label];
        } else if ((role === "AXCheckBox" || role === "AXSwitch") && slackLabel(node) === "Filter unread messages") {
            for (const label of toolbars) note("filter " + label);
        }
        const children = axObject(node, "AXChildren");
        if (children) for (let j = 0; j < children.count && queue.length < 1800; j++) {
            queue.push([children.objectAtIndex(j), group, within]);
        }
    }
    if (first.activity && slackState(first.activity) === true) {
        for (const [view, route] of [["Threads", "unread-threads"], ["All", "unread-activity"]]) {
            const tab = first["tab " + view];
            if (tab && slackState(tab) === true) {
                const filter = first["filter " + view];
                return filter && slackState(filter) === true ? route : null;
            }
        }
        return null;
    }
    return first.todos && slackState(first.todos) === true ? "todos" : null;
}

function slackNavigation(owner, target) {
    if (!$.AXIsProcessTrusted()) throw Error("Allow bunnyhop in Mac Accessibility settings to use Slack navigation.");
    const app = axApp(owner.pid, 0.6);
    if (target === "unread-activity" || target === "unread-threads") {
        slackUnread(owner, app, target === "unread-threads");
        return {};
    }
    const window = axObject(app, "AXFocusedWindow") || axObject(app, "AXMainWindow");
    if (!window) throw Error("Open a Slack workspace window first.");
    if (target === "location") {
        let address;
        const web = findSlackElement(window, ["AXWebArea"], node => {
            const url = axObject(node, "AXURL");
            address = url && text(url.absoluteString);
            return address && new RegExp("^https://app\\.slack\\.com/client/" + SLACK_TEAM + "(?:/|$)").test(address);
        });
        if (!web) throw Error("Open your workspace in the Mac Slack app first.");
        const match = new RegExp("^https://app\\.slack\\.com/client/(" + SLACK_TEAM + ")(?:/(" + SLACK_CHANNEL +
                                 ")(?:[/?#]|$))?").exec(address);
        const title = text(axObject(window, "AXTitle")).match(/^(.{1,100}) \(Channel\)/i);
        return {team: match[1], url: match[2] ? "slack://channel?team=" + match[1] + "&id=" + match[2] : "",
            name: match[2] && title ? title[1] : "Slack channel"};
    }
    if (target === "todos") {
        const todos = findSlackElement(window, [...slackTabRoles, "AXButton"], node => /^to[-‑ ]?dos$/i.test(slackLabel(node)));
        if (!todos) throw Error("Show To-dos in Slack’s navigation bar, then tap again.");
        activate(owner);
        if (Number($.AXUIElementPerformAction(todos, $("AXPress"))) !== 0) throw Error("Slack couldn’t open To-dos.");
    } else throw Error("Unknown Slack destination");
    return {};
}


// Observe the foreground window without activating anything. Only request detailed
// metadata from apps that have a specific destination on the visible deck.
function currentFocus(owner, details) {
    if (!owner) return {routes: []};
    const base = "/apps/" + owner.id;
    const result = {routes: [base]};
    if (!details.includes(owner.bundle) && !details.includes("process_" + owner.instance)) return result;
    try {
        if (scriptedTabs(owner.bundle)) {
            const browser = browserEvents(owner.pid, owner.bundle), w = browser.front();
            const prefix = owner.instance + "_";
            result.routes.unshift(base + "/browser_" + prefix + w);
            // The front tab's address and the window's given name let buttons from before a restart get the outline.
            if (owner.bundle === SAFARI) {
                const index = browser.current(w), url = browser.activeURL(w);
                result.routes.unshift(base + "/tab_" + prefix + safariTabID(w, index, url));
                result.frontAddress = addressHash(url);
            } else {
                result.routes.unshift(base + "/tab_" + prefix + browser.active(w));
                result.frontAddress = addressHash(browser.activeURL(w));
                result.frontGiven = browser.givenName(w);
            }
        } else if (owner.bundle === "com.googlecode.iterm2") {
            const session = Application(owner.pid).currentWindow.currentSession;
            result.routes.unshift("/tab/" + session.id());
            result.tty = session.tty();
        } else {
            result.axOwner = owner.instance;
            if ($.AXIsProcessTrusted() && ["com.openai.codex", "com.anthropic.claudefordesktop", "com.tinyspeck.slackmacgap",
                "ai.opencode.desktop"].includes(owner.bundle)) {
                const app = axApp(owner.pid, 0.25);
                if (owner.bundle === "com.anthropic.claudefordesktop" && !pageExposed.has(owner.instance)) {
                    // Electron apps build their page's accessibility tree only for a program that asks for it.
                    $.AXUIElementSetAttributeValue(app, $("AXManualAccessibility"), $.kCFBooleanTrue);
                    pageExposed.add(owner.instance);
                }
                const w = axObject(app, "AXFocusedWindow");
                if (w) {
                    if (owner.bundle === "com.openai.codex") result.codexTitle = text(axObject(w, "AXTitle"));
                    // The OpenCode app keeps its page out of accessibility. Its window title names the open session.
                    if (owner.bundle === "ai.opencode.desktop") {
                        result.openCodeTitle = text(axObject(w, "AXTitle"));
                        return frontmost(owner, result);
                    }
                    const doc = axObject(w, "AXDocument");
                    const address = value => value && (typeof ObjC.unwrap(value) === "string" ? text(value) : text(value.absoluteString));
                    let url = address(doc);
                    if (!url && !result.codexTitle) findSlackElement(w, ["AXWebArea"], node => {
                        url = address(axObject(node, "AXURL"));
                        return true;
                    });
                    if (owner.bundle === "com.openai.codex") {
                        const match = /^(?:codex:\/\/threads\/|(?:app|codex):\/\/[^/]+\/(?:local|threads?|conversation)\/)([0-9a-f-]{36})\/?$/i.exec(url || "");
                        if (match) result.chat = ["codex", match[1]];
                    } else if (owner.bundle === "com.anthropic.claudefordesktop") {
                        const match = /^(?:https|claude):\/\/claude\.ai\/chat\/([0-9a-f-]{36})\/?$/i.exec(url || "");
                        // The Claude app shows a Claude Code session at an address that names its local session ID.
                        const code = /^https:\/\/claude\.ai\/epitaxy\/local_([0-9a-f-]{36})\/?$/i.exec(url || "");
                        if (match) result.chat = ["claude", match[1]];
                        else if (code) result.chat = ["claude-code", code[1]];
                    } else {
                        const match = new RegExp("^https://app\\.slack\\.com/client/(" + SLACK_TEAM + ")/(" + SLACK_CHANNEL +
                                                 ")(?:[/?#]|$)").exec(url || "");
                        const view = match ? null : slackView(w);
                        if (match) result.routes.unshift("/slack/channel/" + match[1] + "/" + match[2]);
                        else if (view) result.routes.unshift("/slack/" + view);
                    }
                }
            }
        }
    } catch (_) { /* Missing permissions or a closing window leave the app match available. */ }
    return frontmost(owner, result);
}

// Return the focus only while its app is still in front.
function frontmost(owner, result) {
    return isFrontmost(owner) ? result : {routes: []};
}

function handleRequest(request) {
    if (request.op === "prepareSend" || request.op === "dictationSend") return dictationShortcut(request.op);
    if (request.op === "currentFocus" || request.op === "focusedAXWindow") {
        $.CFRunLoopRunInMode($.kCFRunLoopDefaultMode, 0, false);
        const front = $.NSWorkspace.sharedWorkspace.frontmostApplication;
        const pid = Number(front.processIdentifier);
        const apps = runningApps(text(front.bundleIdentifier));
        const owner = apps.find(app => Number(app.pid) === pid);
        if (request.op === "currentFocus") {
            const focus = currentFocus(owner, request.details);
            if (owner && owner.bundle) {
                // Starting or quitting a second copy changes the picker’s app ID.
                // A window/tab still identifies its exact process in either form.
                const base = "/apps/" + owner.id;
                const alias = "/apps/" + (owner.id === owner.bundle ? "process_" + owner.instance : owner.bundle);
                const routes = [];
                for (const route of focus.routes) {
                    routes.push(route);
                    if (route.startsWith(base + "/") || (route === base && owner.id === owner.bundle))
                        routes.push(alias + route.slice(base.length));
                }
                focus.routes = routes;
            }
            return focus;
        }
        const known = owner && owner.instance === request.instance && axWindows.get(owner.instance);
        if (!known || !known.length || !$.AXIsProcessTrusted()) return {};
        const app = axApp(pid, 0.25);
        const w = readAX(app, "AXFocusedWindow");
        const match = w && known.find(entry => $.CFEqual(entry.window, w));
        return match ? {route: "/apps/" + owner.id + "/" + match.id} : {};
    }
    // Most pins identify one bundle. Leave full enumeration and AX cache cleanup
    // to discovery; process-specific pins still resolve against the full list.
    const byBundle = request.app && !request.app.startsWith("process_") &&
        ["focus", "chat", "icon", "slackView", "slackLocation"].includes(request.op);
    const apps = runningApps(byBundle ? request.app : null);
    if (!byBundle) {
        const live = new Set(apps.map(app => app.instance));
        for (const [pid, entry] of processStarts) if (entry.app.isTerminated) processStarts.delete(pid);
        for (const id of axWindows.keys()) if (!live.has(id)) axWindows.delete(id);
    }
    if (request.op === "apps") {
        return {items: apps.map(({id, name, bundle}) => {
            const item = {id, name, running: true};
            if (scriptedTabs(bundle)) item.browserTabs = true;
            return item;
        })};
    }
    let owner = request.app ? apps.find(app => app.id === request.app || "process_" + app.instance === request.app)
                            : apps.find(app => app.name === request.name);
    if (!owner && request.op === "focus" && typeof request.window === "string") {
        const match = /^(?:browser|tab)_([0-9]+_[0-9.]+)_[0-9]+$/.exec(request.window);
        if (match) owner = apps.find(app => app.bundle === request.app && app.instance === match[1]);
    }
    if (request.op === "icon") return appIcon(owner, request.app);
    if (!owner) throw Error("This app is closed. Open it on your Mac to use this button.");
    if (request.op === "slackLocation") return slackNavigation(owner, "location");
    if (request.op === "slackView") return slackNavigation(owner, request.view);
    if (request.op === "chat") { openChat(owner, request.url); return {}; }
    if (request.op === "windows") return {items: windowList(owner)};
    if (request.op === "browserTabs") return {items: browserTabs(owner)};
    if (request.op === "focus") {
        if (request.window) focusWindow(owner, request.window, request.remembered);
        else activate(owner);
        return {};
    }
    throw Error("Unknown operation");
}
