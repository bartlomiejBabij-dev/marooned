import os
import unittest

from marooned.text import address, age, plural, printable, quoted, shorten, shorten_path, size

HOUR, DAY = 3600, 86400


class TextTest(unittest.TestCase):
    def test_plural(self):
        self.assertEqual(plural(1, "branch"), "1 branch")
        self.assertEqual(plural(2, "branch"), "2 branches")
        self.assertEqual(plural(0, "stash"), "0 stashes")
        self.assertEqual(plural(1234, "commit"), "1,234 commits")

    def test_age(self):
        now = 1_000_000_000
        for seconds, expected in (
            (-5, "just now"),
            (59, "just now"),
            (60, "1 minute ago"),
            (3 * HOUR, "3 hours ago"),
            (DAY, "yesterday"),
            (13 * DAY, "13 days ago"),
            (14 * DAY, "2 weeks ago"),
            (61 * DAY, "2 months ago"),
            (729 * DAY, "24 months ago"),
            (730 * DAY, "2 years ago"),
        ):
            with self.subTest(seconds=seconds):
                self.assertEqual(age(now - seconds, now), expected)
        self.assertEqual(age(0), "unknown")

    def test_size(self):
        for count, expected in (
            (0, "0 B"),
            (999, "999 B"),
            (1000, "1.0 kB"),
            (99_949, "99.9 kB"),
            (99_950, "100 kB"),
            (12_400_000, "12.4 MB"),
            (3_000_000_000_000, "3.0 TB"),
        ):
            with self.subTest(count=count):
                self.assertEqual(size(count), expected)

    def test_address_hides_passwords(self):
        for url, expected in (
            ("https://github.com/ada/api.git", "github.com/ada/api"),
            ("git@github.com:ada/api.git", "github.com/ada/api"),
            ("ssh://git@host:2222/api", "host:2222/api"),
            ("https://ada:token@host/api.git", "host/api"),
            ("https://ada:p@ss@host/api.git", "host/api"),
            ("https://token@host/api", "host/api"),
            ("C:\\code\\api", "C:\\code\\api"),
            ("/srv/git/api.git/", "/srv/git/api"),
        ):
            with self.subTest(url=url):
                self.assertEqual(address(url), expected)

    def test_printable_removes_control_characters(self):
        self.assertEqual(printable("a\033[31mred\n\u202egnp.exe"), "a?[31mred??gnp.exe")
        self.assertEqual(printable("zażółć 日本 🎉"), "zażółć 日本 🎉")

    def test_shorten(self):
        self.assertEqual(shorten("abcdef", 6), "abcdef")
        self.assertEqual(shorten("abcdefg", 6), "abcde…")
        self.assertEqual(shorten_path("~/code/a-very-long-name/api", 16), "~/cod…g-name/api")
        self.assertEqual(len(shorten_path("x" * 80, 30)), 30)

    def test_quoted(self):
        self.assertEqual(quoted("~/code"), "~/code")
        marks = '"' if os.name == "nt" else "'"
        self.assertEqual(quoted("~/my code"), f"{marks}~/my code{marks}")
