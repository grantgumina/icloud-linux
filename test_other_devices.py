"""Changes on other devices that meet changes here which have yet to be sent."""

import os
import unittest

import test_concurrent_changes

THEIRS = test_concurrent_changes.THEIRS


class OtherDeviceTestCase(test_concurrent_changes.ConcurrencyTestCase):
    def move_on_icloud(self, path, new_path):
        folder, name = os.path.split(new_path)
        item = self.cloud.items[self.cloud.find(path)]
        item.update(parent=self.cloud.find(folder), name=name, structure=item["structure"] + 1)


class RenamedFolderTests(OtherDeviceTestCase):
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


class MovedIntoDeletedFolderTests(OtherDeviceTestCase):
    """Another device moves something into a folder that was deleted here, before that was sent."""

    def setUp(self):
        super().setUp()
        self.have("/Old/", "/Old/x", "/keep", "/Dir/", "/Dir/y")

    def move_into_it(self):
        for path in ("/keep", "/Dir"):
            self.move_on_icloud(path, "/Old" + path)

    def test_goes_with_the_folder(self):
        self.remove("/Old")
        self.move_into_it()
        self.crawl()
        self.assertEqual(self.local(), {"/Dir": None, "/Dir/y": b"/Dir/y", "/keep": b"/keep"})
        self.assert_contents()


if __name__ == "__main__":
    unittest.main()
