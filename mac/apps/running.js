// The running apps, their accessibility elements, activation, icons, and chat links.
ObjC.import("AppKit");
ObjC.import("ApplicationServices");

const text = value => ObjC.unwrap(value) || "";

const processStarts = new Map();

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

// Message bodies, text fields, and lists are never needed to find a control or a page, so searches skip them.
const contentRoles = new Set(["AXTextArea", "AXTextField", "AXSecureTextField", "AXStaticText", "AXList",
    "AXTable", "AXRow", "AXCell", "AXOutline"]);

// The first element below root, breadth first, that has one of the roles and matches. The search reads at most
// 1400 elements.
function findElement(root, roles, matches) {
    if (!root) return null;
    const queue = [root];
    for (let i = 0; i < queue.length && i < 1400; i++) {
        const node = queue[i], role = text(axObject(node, "AXRole"));
        if (contentRoles.has(role)) continue;
        if (roles.includes(role) && matches(node)) return node;
        const children = axObject(node, "AXChildren");
        if (children) for (let j = 0; j < children.count && queue.length < 1800; j++) queue.push(children.objectAtIndex(j));
    }
    return null;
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
