"""Changes on other devices that meet changes here which have yet to be sent."""

import unittest

import test_concurrent_changes

THEIRS = test_concurrent_changes.THEIRS


class RenamedFolderTests(test_concurrent_changes.ConcurrencyTestCase):
    """A folder in one that was renamed here is checked before that was sent."""

    def setUp(self):
        super().setUp()
        self.have("/A/", "/A/B/", "/A/B/f", "/D/")

    def each_new_place(self):
        for place in ("/C", "/D/A"):
            with self.subTest(place=place):
                self.rename("/A", place)
                yield place
                self.rename(place, "/A")
                if not self.mirror.exists("/A/B/f"):
                    self.write("/A/B/f", b"/A/B/f")
                self.settle()

    def test_saved(self):
        for place in self.each_new_place():
            self.write(place + "/B/f", b"mine")
            self.engine._refresh_folders([place + "/B"])
            self.assertEqual(self.mirror.listdir(place + "/B"), ["f"])
            self.assert_contents(b"mine")

    def test_deleted_or_renamed(self):
        for place in self.each_new_place():
            self.remove(place + "/B/f")
            self.engine._refresh_folders([place + "/B"])
            self.assert_contents()
        self.rename("/A", "/C")
        self.rename("/C/B/f", "/C/B/g")
        self.engine._refresh_folders(["/C/B"])
        self.settle()
        self.assertEqual(self.local(), {"/C": None, "/C/B": None, "/C/B/g": b"/A/B/f", "/D": None})

    def test_checked_again_when_the_rename_was_sent(self):
        self.rename("/A", "/C")
        self.engine.sync_dirty_entries()
        self.cloud.add("/C/B/new", THEIRS)
        self.engine._refresh_folders(["/C/B"])
        self.assertTrue(self.mirror.exists("/C/B/new"))


if __name__ == "__main__":
    unittest.main()
