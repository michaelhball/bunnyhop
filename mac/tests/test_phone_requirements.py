"""Check that the phone apps never ask for a Mac companion newer than the one in this repository."""
import plistlib
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REQUIREMENTS = {
    "Android": (ROOT / "android/app/src/main/java/dev/bunnyhop/MacConnection.kt", r'const val REQUIRED = "([0-9.]+)"'),
    "iOS": (ROOT / "ios/Connection/MacConnection.swift", r'static let required = "([0-9.]+)"'),
}


def numbers(version):
    return tuple(int(part) for part in version.split("."))


class PhoneRequirementTest(unittest.TestCase):
    def test_phones_require_at_most_the_current_companion_version(self):
        with open(ROOT / "mac/app/Info.plist", "rb") as file:
            companion = plistlib.load(file)["CFBundleShortVersionString"]
        for platform, (path, pattern) in REQUIREMENTS.items():
            with self.subTest(platform):
                required = re.search(pattern, path.read_text(encoding="utf-8"))
                self.assertIsNotNone(required, f"{path.relative_to(ROOT)} names no required Mac version")
                self.assertLessEqual(numbers(required[1]), numbers(companion))


if __name__ == "__main__":
    unittest.main()
