"""Check the Google Play listing in fastlane/metadata against the limits Google Play enforces on upload.

A release uploads the listing in the same Play edit as the app, so a listing that Google Play refuses also holds
back the app. These checks run on every push, before a release is tagged.
"""
import struct
import unittest
from pathlib import Path

LISTING = Path(__file__).resolve().parents[2] / "fastlane/metadata/android/en-US"
TEXT_LIMITS = {"title.txt": 30, "short_description.txt": 80, "full_description.txt": 4000}
RELEASE_NOTES_LIMIT = 500
# Google Play takes 2 to 8 phone screenshots, and up to 8 for each tablet size.
SCREENSHOT_COUNTS = {"phoneScreenshots": (2, 8), "sevenInchScreenshots": (0, 8), "tenInchScreenshots": (0, 8)}
FIXED_SIZES = {"featureGraphic.png": (1024, 500), "icon.png": (512, 512)}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def png_size(path):
    """Return the width and height that a PNG file's header gives."""
    header = path.read_bytes()[:24]
    if not header.startswith(PNG_SIGNATURE):
        raise AssertionError(f"{path.relative_to(LISTING)} is not a PNG file")
    return struct.unpack(">II", header[16:24])


def text(path):
    return path.read_text(encoding="utf-8").strip()


class PlayListingTest(unittest.TestCase):
    def test_listing_text_fits_google_play_limits(self):
        for name, limit in TEXT_LIMITS.items():
            with self.subTest(name):
                self.assertTrue(1 <= len(text(LISTING / name)) <= limit, f"{name} needs 1 to {limit} characters")

    def test_release_notes_fit_google_play_limit(self):
        for path in sorted((LISTING / "changelogs").glob("*.txt")):
            with self.subTest(path.name):
                self.assertTrue(1 <= len(text(path)) <= RELEASE_NOTES_LIMIT,
                                f"{path.name} needs 1 to {RELEASE_NOTES_LIMIT} characters")

    def test_each_device_size_has_an_accepted_number_of_screenshots(self):
        for folder, (fewest, most) in SCREENSHOT_COUNTS.items():
            with self.subTest(folder):
                files = [path for path in (LISTING / "images" / folder).glob("*") if not path.name.startswith(".")]
                self.assertTrue(fewest <= len(files) <= most, f"{folder} needs {fewest} to {most} screenshots")

    def test_screenshots_have_accepted_dimensions(self):
        # Each side measures 320 to 3840 pixels, and the long side is at most twice the short side.
        for folder in SCREENSHOT_COUNTS:
            for path in sorted((LISTING / "images" / folder).glob("*")):
                if path.name.startswith("."):
                    continue
                with self.subTest(str(path.relative_to(LISTING))):
                    short, long = sorted(png_size(path))
                    self.assertTrue(320 <= short and long <= 3840 and long <= 2 * short, f"{short}x{long} pixels")

    def test_feature_graphic_and_icon_have_required_sizes(self):
        for name, size in FIXED_SIZES.items():
            with self.subTest(name):
                self.assertEqual(png_size(LISTING / "images" / name), size)


if __name__ == "__main__":
    unittest.main()
