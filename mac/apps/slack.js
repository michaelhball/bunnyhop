// Slack's channel address, its saved views, and the controls that open them.
// Slack workspace and channel IDs in its web client's addresses.
const SLACK_TEAM = "T[A-Z0-9]{2,31}", SLACK_CHANNEL = "[CG][A-Z0-9]{2,31}";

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
