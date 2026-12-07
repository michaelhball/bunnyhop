// Superwhisper's Send shortcut, posted only while the same Mac window and field stay focused.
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
