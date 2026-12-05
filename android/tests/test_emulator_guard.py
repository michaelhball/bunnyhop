import os
import unittest
from unittest.mock import patch

from android.tests import scanner_smoke
from android.tests.scanner_smoke import adb


class EmulatorGuardTest(unittest.TestCase):
    def setUp(self):
        scanner_smoke.stop_server_at_exit.cache_clear()

    def test_refuses_unsafe_hosts_and_targets_before_starting_a_process(self):
        for system, serial in [("win32", "emulator-5554"), ("linux", ""), ("linux", "phone"), ("darwin", "phone")]:
            with self.subTest(system=system, serial=serial), patch("sys.platform", system), \
                    patch.dict(os.environ, {"ANDROID_SERIAL": serial}), patch("subprocess.check_output") as spawn:
                with self.assertRaises(SystemExit):
                    adb("get-state")
                spawn.assert_not_called()

    def test_linux_uses_the_named_emulator(self):
        with patch("sys.platform", "linux"), patch.dict(os.environ, {"ANDROID_SERIAL": "emulator-5554"}), \
                patch("subprocess.check_output", return_value="device\n") as spawn, patch("atexit.register") as register:
            self.assertEqual(adb("get-state"), "device")
            spawn.assert_called_once_with(["adb", "-s", "emulator-5554", "get-state"], text=True, timeout=30)
            register.assert_not_called()

    def test_macos_uses_the_named_emulator_and_stops_the_server_at_exit(self):
        with patch("sys.platform", "darwin"), patch.dict(os.environ, {"ANDROID_SERIAL": "emulator-5554"}), \
                patch("subprocess.check_output", return_value="device\n") as spawn, patch("atexit.register") as register:
            adb("get-state")
            adb("get-state")
            self.assertEqual(spawn.call_count, 2)
            register.assert_called_once()
            self.assertEqual(register.call_args.args[1], ["adb", "kill-server"])
