import plistlib
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

from mac.iterm_focus import APP_SCRIPTS, ScriptWorker


@unittest.skipUnless(sys.platform == "darwin", "requires a macOS application session")
class AppRefreshTest(unittest.TestCase):
    def test_running_worker_sees_an_app_launch_and_quit(self):
        worker = ScriptWorker(*APP_SCRIPTS)
        self.addCleanup(worker.close)
        bundle_id = "dev.bunnyhop.test.refresh-" + uuid.uuid4().hex

        def listed():
            return any(row["id"] == bundle_id for row in worker.call({"op": "apps"})["items"])

        def wait_for(expected):
            deadline = time.monotonic() + 5
            while listed() != expected:
                if time.monotonic() >= deadline:
                    self.fail(f"The running app picker did not observe the app's {'launch' if expected else 'exit'}")
                time.sleep(0.05)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            bundle = root / "Refresh Fixture.app"
            executable = bundle / "Contents" / "MacOS" / "RefreshFixture"
            executable.parent.mkdir(parents=True)
            (bundle / "Contents" / "Info.plist").write_bytes(plistlib.dumps({
                "CFBundleIdentifier": bundle_id, "CFBundleName": "Refresh Fixture",
                "CFBundleExecutable": executable.name, "CFBundlePackageType": "APPL",
            }))
            # A regular app with no windows, launched hidden. Only this fixture
            # responds to the stop file; its deadline also covers test interruption.
            source = root / "main.swift"
            source.write_text("""
import AppKit
let app = NSApplication.shared
let stop = Bundle.main.bundleURL.deletingLastPathComponent().appendingPathComponent("stop").path
let deadline = Date().addingTimeInterval(15)
Timer.scheduledTimer(withTimeInterval: 0.05, repeats: true) { _ in
    if Date() >= deadline || FileManager.default.fileExists(atPath: stop) { app.terminate(nil) }
}
app.run()
""")
            subprocess.run(["xcrun", "swiftc", str(source), "-o", str(executable)], check=True)
            self.assertFalse(listed())
            original = worker.process
            launcher = subprocess.Popen(["open", "-gnjW", str(bundle)])
            try:
                wait_for(True)
            finally:
                (root / "stop").touch()
                self.assertEqual(launcher.wait(timeout=20), 0)
            wait_for(False)
            self.assertIs(worker.process, original)
            with self.assertRaisesRegex(ValueError, "app is closed"):
                worker.call({"op": "focus", "app": bundle_id})
