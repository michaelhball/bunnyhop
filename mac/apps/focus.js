// The window in front, as the routes of the buttons that lead to it.
// App instances that were asked to expose their page to accessibility.
const pageExposed = new Set();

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
