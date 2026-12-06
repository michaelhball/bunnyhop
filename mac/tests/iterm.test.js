const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function fixture(active, raisesWindow) {
    let front = 1;
    const calls = [];
    const session = {id: () => "target", tty: () => "/dev/target", select() {}, variable: () => ""};
    const window = {id: () => 2, miniaturized: () => false, currentSession: session,
        tabs: [{currentSession: () => session, select() {}}],
        select() { calls.push("select"); if (raisesWindow) front = 2; }};
    const app = {running: () => true, frontmost: () => active, currentWindow: window,
        windows: {byId: () => window}, activate() { calls.push("activate"); active = true; front = 1; }};
    const env = vm.createContext({Application: () => app, delay() {},
        ObjC: {import() {}, bindFunction() {}, deepUnwrap: x => x},
        $: {CFRelease() {}, NSRunningApplication: {runningApplicationsWithBundleIdentifier: () => ({firstObject: {processIdentifier: 7}})},
            CGWindowListCopyWindowInfo: () => [{kCGWindowOwnerPID: 7, kCGWindowNumber: front, kCGWindowLayer: 0}]}});
    for (const file of ["../iterm.js", "../serve.js"]) vm.runInContext(fs.readFileSync(path.join(__dirname, file), "utf8"), env);
    return {calls, hop: () => env.accessTab(["target", 2, 0])};
}

test("iTerm activates before raising and skips selection only for a visibly focused window", () => {
    const f = fixture(false, true);
    assert.equal(f.hop(), "/dev/target");
    assert.equal(f.hop(), "/dev/target");
    assert.deepEqual(f.calls, ["activate", "select"]);
});

test("a session selected on another Desktop cannot acknowledge a failed focus", () => {
    const f = fixture(true, false);
    assert.throws(f.hop, /bring that iTerm window forward/);
    assert.deepEqual(f.calls, ["select"]);
});
