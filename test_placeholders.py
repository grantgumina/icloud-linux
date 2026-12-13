"""Files that are not downloaded yet, for which the mirror only has zeros."""

import errno
import os
import unittest
from unittest.mock import Mock

import test_moves_and_deletes


class PlaceholderTestCase(test_moves_and_deletes.CloudTestCase):
    def have_placeholders(self, *paths):
        """Like have(), but leave the files undownloaded."""
        for path in paths:
            self.cloud.add(path.rstrip("/"), None if path.endswith("/") else path.encode())
        self.check()

    def check(self):
        """Apply iCloud's current state without downloading anything."""
        snapshot = self.engine._crawl_remote_snapshot()
        return self.engine._apply_remote_snapshot(snapshot)

    def change_on_icloud(self, path, body=b"theirs, and longer", **changes):
        item = self.cloud.items[self.cloud.find(path)]
        item.update(body=body, content=item["content"] + 1, **changes)

    def read(self, path):
        opened = self.fs.open(path, os.O_RDONLY)
        return opened or self.fs.read(path, 1000, 0)

    def is_downloaded(self, path):
        return bool(self.state.get_entry(path)["hydrated"])


class ReadingTests(PlaceholderTestCase):
    def test_renamed_or_touched_file_is_downloaded_when_read(self):
        self.have_placeholders("/a", "/b")
        self.rename("/a", "/c")
        self.assertEqual(self.fs.utime("/b", (1, 1)), 0)
        self.assertEqual(self.fs.read("/c", 100, 0), b"/a")
        self.assertEqual(self.read("/b"), b"/b")
        self.assert_everywhere({"/b": b"/b", "/c": b"/a"})

    def test_open_fails_if_a_renamed_file_cannot_be_downloaded(self):
        self.have_placeholders("/a")
        self.rename("/a", "/c")
        self.cloud.get_file = Mock(side_effect=ConnectionError("offline"))
        self.assertEqual(self.fs.open("/c", os.O_RDONLY), -errno.EIO)
        self.assertEqual(self.fs.read("/c", 100, 0), -errno.EIO)

    def test_renamed_file_is_not_read_without_a_session(self):
        self.have_placeholders("/a")
        self.rename("/a", "/c")
        self.fs.api = self.fs.sync_engine = None
        self.assertEqual(self.fs.read("/c", 100, 0), -errno.EIO)

    def test_excluded_file_is_not_read_as_zeros(self):
        self.have_placeholders("/Big/", "/Big/x")
        self.engine.exclude_paths = ["/Big"]
        self.assertEqual(self.fs.open("/Big/x", os.O_RDONLY), -errno.EACCES)
        self.assertEqual(self.fs.read("/Big/x", 100, 0), -errno.EIO)

    def test_file_without_contents_anywhere_is_not_made_up(self):
        self.have_placeholders("/a", "/b", "/c")
        for path in ("/a", "/b", "/c"):
            self.state.clear_remote_identity(path)
        self.assertEqual(self.fs.open("/a", os.O_RDONLY), -errno.EIO)
        self.assertEqual(self.fs.write("/a", b"x", 1), -errno.EIO)
        self.assertEqual(self.fs.rename("/a", "/b"), -errno.EIO)
        self.cloud.items = {key: item for key, item in self.cloud.items.items() if not item["parent"]}
        self.engine.sync_dirty_entries()
        self.assertEqual(self.cloud.log, [])
        self.assertEqual(self.local(), {})
        self.assertEqual(self.state.list_entries(), [])

    def test_startup_drops_files_without_contents_anywhere(self):
        self.have("/mine", "/lost")
        self.have_placeholders("/a", "/renamed")
        self.rename("/renamed", "/b")
        for path in ("/a", "/mine", "/lost"):
            self.state.clear_remote_identity(path)
        self.mirror.remove_file("/lost")
        self.engine._reconcile_persistent_cache()
        self.assertEqual([entry["path"] for entry in self.state.list_entries()], ["/b", "/mine"])
        self.assertEqual(sorted(self.mirror.listdir("/")), [self.TRASH[1:], "b", "mine"])
        self.assertFalse(self.is_downloaded("/b"))


class TrashingTests(PlaceholderTestCase):
    def test_renamed_then_trashed_and_undone(self):
        for send_first in (False, True):
            with self.subTest(send_first=send_first):
                self.have_placeholders("/a")
                self.rename("/a", "/b")
                self.trash("/b")
                self.assertEqual(self.mirror.read(self.TRASH + "/files/b", 100, 0), b"/a")
                if send_first:
                    self.engine.sync_dirty_entries()
                self.undo("/b")
                self.assert_everywhere({"/b": b"/a"})
                self.remove("/b")
                self.assert_everywhere({})

    def test_not_trashed_if_it_changed_on_icloud_meanwhile(self):
        self.have_placeholders("/a")
        download = self.engine.ensure_local_file

        def download_then_change(path):
            download(path)
            self.change_on_icloud("/a")
            self.check()

        self.engine.ensure_local_file = download_then_change
        self.assertEqual(self.fs.rename("/a", self.TRASH + "/files/a"), -errno.EIO)
        self.engine.ensure_local_file = download
        self.assert_everywhere({"/a": b"theirs, and longer"})


if __name__ == "__main__":
    unittest.main()
