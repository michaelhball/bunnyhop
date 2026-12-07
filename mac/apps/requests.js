// Inputs are data from the paired remote. Only existing foreground applications
// and their own windows are eligible. No URLs, commands or paths are accepted.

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
