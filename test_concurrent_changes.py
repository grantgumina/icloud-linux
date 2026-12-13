"""What programs, checks of iCloud and downloads do to the same files at the same time."""

import errno
import os
import threading
import unittest
from unittest.mock import Mock

import test_placeholders
from driver import TRASH_PARENT_ID

THEIRS = b"theirs, and longer"


class ConcurrencyTestCase(test_placeholders.PlaceholderTestCase):
    def meanwhile(self, owner, name, action, before=False):
        """Have another thread do *action* once, when *owner*'s method *name* is called next.

        It gets half a second before this thread goes on. If it has to wait for
        this one until then, it is done when the test calls finish().
        """
        original = getattr(owner, name)
        self.threads = []

        def wrapped(*args, **kwargs):
            def act():
                if not self.threads:
                    self.threads.append(threading.Thread(target=action))
                    self.threads[0].start()
                    self.threads[0].join(0.5)

            if before:
                act()
            result = original(*args, **kwargs)
            if not before:
                act()
            return result

        setattr(owner, name, wrapped)
        self.addCleanup(setattr, owner, name, original)

    def finish(self):
        self.assertTrue(self.threads, "the other thread was never started")
        self.threads[0].join(10)
        self.assertFalse(self.threads[0].is_alive())

    def delete_on_icloud(self, path):
        self.cloud.items[self.cloud.find(path)]["parent"] = TRASH_PARENT_ID


class DownloadTests(ConcurrencyTestCase):
    """What happens to a file while it is being downloaded."""

    def setUp(self):
        super().setUp()
        self.have_placeholders("/A/", "/A/x")

    def during_download(self, action):
        get_file = self.cloud.get_file

        def respond(*args, **kwargs):
            answer = get_file(*args, **kwargs).iter_content(1)

            def chunks(_size):
                yield from answer
                self.cloud.get_file = get_file
                action()

            return Mock(iter_content=chunks)

        self.cloud.get_file = respond

    def test_new_version_found(self):
        self.during_download(lambda: (self.change_on_icloud("/A/x"), self.check()))
        self.assertEqual(self.read("/A/x"), THEIRS)
        self.assertEqual(self.fs.write("/A/x", b"T", 0), 1)
        self.engine.sync_dirty_entries()
        self.assertEqual(self.cloud.tree()["/A/x"], b"T" + THEIRS[1:])

    def test_fails_if_it_never_stays_the_same(self):
        get_file = self.cloud.get_file

        def change_each_time(*args, **kwargs):
            answer = get_file(*args, **kwargs)
            self.change_on_icloud("/A/x")
            self.check()
            return answer

        self.cloud.get_file = change_each_time
        self.assertEqual(self.fs.open("/A/x", os.O_RDONLY), -errno.EIO)
        self.assertFalse(self.is_downloaded("/A/x"))

    def test_deleted_here(self):
        self.during_download(lambda: self.remove("/A/x"))
        self.engine.ensure_local_file("/A/x")
        self.assertEqual(self.local(), {"/A": None})
        self.assert_everywhere({"/A": None})

    def test_folder_deleted_on_icloud(self):
        self.during_download(lambda: (self.delete_on_icloud("/A"), self.check()))
        self.engine.ensure_local_file("/A/x")
        self.assertEqual(self.local(), {})

    def test_renamed_here(self):
        self.during_download(lambda: self.rename("/A/x", "/A/y"))
        self.engine.ensure_local_file("/A/x")
        self.assertEqual(self.local(), {"/A": None, "/A/y": b"/A/x"})
        self.assertTrue(self.is_downloaded("/A/y"))
        self.assert_everywhere({"/A": None, "/A/y": b"/A/x"})

    def test_folder_renamed_here(self):
        self.during_download(lambda: self.rename("/A", "/B"))
        self.engine.ensure_local_file("/A/x")
        self.assert_everywhere({"/B": None, "/B/x": b"/A/x"})

    def test_failed_download_of_a_new_version_does_not_turn_zeros_into_contents(self):
        self.engine.ensure_local_file("/A/x")
        self.engine.revalidate_on_open = True
        self.change_on_icloud("/A/x")

        def change_again_and_fail(*args, **kwargs):
            self.change_on_icloud("/A/x", b"newest")
            self.check()
            raise ConnectionError("offline")

        get_file, self.cloud.get_file = self.cloud.get_file, change_again_and_fail
        self.assertFalse(self.engine.revalidate_file("/A/x"))
        self.assertFalse(self.is_downloaded("/A/x"))
        self.cloud.get_file = get_file
        self.assertEqual(self.read("/A/x"), b"newest")


if __name__ == "__main__":
    unittest.main()
