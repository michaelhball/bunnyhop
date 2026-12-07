import unittest

from mac.tests.phone_replies import FIXTURE, replies, text


class PhoneRepliesTest(unittest.TestCase):
    def test_the_phones_decode_the_replies_the_companion_sends(self):
        self.assertEqual(FIXTURE.read_text(), text(replies()),
                         "The companion's replies changed. Refresh them with: python3 -m mac.tests.phone_replies")


if __name__ == "__main__":
    unittest.main()
