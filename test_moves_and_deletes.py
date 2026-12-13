import errno
import os
import time
import unittest
from unittest.mock import Mock

import test_driver
from driver import ROOT_DRIVEWSID, TRASH_PARENT_ID
from pyicloud.services.drive import DriveNode


class FakeICloud:
    """iCloud Drive in memory, at the level of pyicloud's DriveService.

    As on the real one, two items in a folder never have the same name, a
    change needs the item's current etag, and refusals come as a status.
    """

    service_root, params = "https://drive", {}

    def __init__(self):
        self.items = {ROOT_DRIVEWSID: {"type": "FOLDER", "name": "root", "parent": None}}
        self.session = self
        self.log = []  # What was done, as (what, path before it).
        self.refuse = set()  # Such changes are answered with UNKNOWN.

    def add(self, path, body=None):
        return self._new(self.find(os.path.dirname(path)), os.path.basename(path), body)

    def _new(self, parent, name, body):
        remote_id = "item-%d" % len(self.items)
        kind = "FOLDER" if body is None else "FILE"
        self.items[remote_id] = {
            "type": kind, "name": self._free_name(parent, name), "parent": parent, "body": body, "structure": 1, "content": 1,
        }
        return remote_id

    def _free_name(self, parent, name):
        taken, number, free = {self.items[child]["name"] for child in self._children(parent)}, 2, name
        while free in taken:
            base, extension = os.path.splitext(name)
            free, number = "%s %d%s" % (base, number, extension), number + 1
        return free

    def _children(self, folder):
        return [remote_id for remote_id, item in self.items.items() if item["parent"] == folder]

    def find(self, path):
        found = ROOT_DRIVEWSID
        for name in path.strip("/").split("/") if path.strip("/") else []:
            found = next(child for child in self._children(found) if self.items[child]["name"] == name)
        return found

    def path(self, remote_id):
        """Return where an item is; what is in Recently Deleted starts with TRASH_ROOT."""
        names = []
        while remote_id not in (ROOT_DRIVEWSID, TRASH_PARENT_ID):
            names.append(self.items[remote_id]["name"])
            remote_id = self.items[remote_id]["parent"]
        return ("" if remote_id == ROOT_DRIVEWSID else remote_id) + "/" + "/".join(reversed(names))

    def tree(self):
        """Return {path: contents, or None for a folder} of what is not deleted."""
        paths = {self.path(remote_id): item.get("body") for remote_id, item in self.items.items()}
        return {path: body for path, body in sorted(paths.items()) if path.startswith("/") and path != "/"}

    def _data(self, remote_id):
        item = self.items[remote_id]
        data = {"drivewsid": remote_id, "docwsid": remote_id, "name": item["name"], "type": item["type"],
                "parentId": item["parent"], "zone": "z", "status": "OK"}
        if item["parent"]:
            data["etag"] = "%d::%d" % (item["structure"], item["content"])
        if item["type"] == "FILE":
            data.update(size=len(item["body"]), dateModified="2026-01-01T00:00:00Z")
        return data

    def get_node_data(self, remote_id, share_id=None):
        data = self._data(remote_id)
        if data["type"] == "FOLDER":
            data["items"] = [self._data(child) for child in self._children(remote_id)]
        return data

    @property
    def root(self):
        return DriveNode(self, self.get_node_data(ROOT_DRIVEWSID))

    def post(self, url, json, **kwargs):  # Lists several folders.
        return Mock(json=Mock(return_value=[self.get_node_data(item["drivewsid"]) for item in json]))

    def _raise_if_error(self, response):
        pass

    def _change(self, what, remote_id, etag, **changes):
        path = self.path(remote_id)
        if (what, path) in self.refuse or path.startswith(TRASH_PARENT_ID):
            return {"items": [{"drivewsid": remote_id, "parentId": self.items[remote_id]["parent"], "status": "UNKNOWN"}]}
        if etag != self._data(remote_id)["etag"]:
            return {"items": [{**self._data(remote_id), "status": "ETAG_CONFLICT"}]}
        item = self.items[remote_id]
        parent = changes.get("parent", item["parent"])
        item["parent"] = None  # Its own name isn't taken.
        item.update(parent=parent, name=self._free_name(parent, changes.get("name", item["name"])))
        item["structure"] += 1
        self.log.append((what, path))
        return {"items": [self._data(remote_id)]}

    def move_items_to_trash(self, remote_id, etag):
        return self._change("trash", remote_id, etag, parent=TRASH_PARENT_ID)

    def rename_items(self, remote_id, etag, name):
        return self._change("rename", remote_id, etag, name=name)

    def move_nodes_to_node(self, nodes, destination):
        return self._change("move", nodes[0].data["drivewsid"], nodes[0].data["etag"], parent=destination.data["drivewsid"])

    def create_folders(self, parent, name):
        if self._free_name(parent, name) != name:
            return {"folders": [{"status": "UNKNOWN"}]}
        self.log.append(("mkdir", self.path(self._new(parent, name, None))))
        return {"folders": [{"status": "OK"}]}

    def send_file(self, parent, stream, zone=None):
        self.log.append(("upload", self.path(self._new(parent, stream.name, stream.read()))))

    def update_file(self, parent_node, node, stream):
        item = self.items[node.data["drivewsid"]]
        item.update(body=stream.read(), content=item["content"] + 1)
        self.log.append(("update", self.path(node.data["drivewsid"])))

    def get_file(self, remote_id, zone=None, **kwargs):
        return Mock(iter_content=lambda size: iter([self.items[remote_id]["body"]]))


class CloudTestCase(test_driver.DesktopTestCase):
    """A mounted folder and a fake iCloud that keeps its own items."""

    def setUp(self):
        super().setUp()
        self.cloud = self.api.drive = FakeICloud()
        self.engine._upload_new_version = self.cloud.update_file

    def have(self, *paths):
        """Put items on iCloud and sync them. Folders end with "/"; a file has its path as contents."""
        for path in paths:
            self.cloud.add(path.rstrip("/"), None if path.endswith("/") else path.encode())
        self.crawl()

    def crawl(self):
        later = int(time.time()) + 60
        snapshot = self.engine._crawl_remote_snapshot()
        applied = self.engine._apply_remote_snapshot(snapshot, crawl_started_at=later)
        for path in self.state.list_unhydrated_paths():
            self.engine.ensure_local_file(path)
        return applied

    def write(self, path, body):
        if not self.mirror.exists(path):
            self.assertEqual(self.fs.create(path, 0o644), 0)
        self.assertEqual(self.fs.truncate(path, 0), 0)
        self.assertEqual(self.fs.write(path, body, 0), len(body))

    def rename(self, oldpath, newpath):
        self.assertEqual(self.fs.rename(oldpath, newpath), 0)

    def remove(self, path):
        """Like rm -rf."""
        if not self.mirror.is_dir(path):
            return self.assertEqual(self.fs.unlink(path), 0)
        for name in self.mirror.listdir(path):
            self.remove(path + "/" + name)
        self.assertEqual(self.fs.rmdir(path), 0)

    def trash(self, path):
        self.rename(path, self.TRASH + "/files/" + os.path.basename(path))

    def undo(self, path):
        self.rename(self.TRASH + "/files/" + os.path.basename(path), path)

    def local(self):
        """Return {path: contents, or None for a folder} of what the user sees."""
        found, folders = {}, ["/"]
        while folders:
            folder = folders.pop()
            for name in self.mirror.listdir(folder):
                path = folder.rstrip("/") + "/" + name
                if path == self.TRASH:
                    continue
                found[path] = None if self.mirror.is_dir(path) else self.mirror.read(path, 1000, 0)
                if found[path] is None:
                    folders.append(path)
        return dict(sorted(found.items()))

    def assert_everywhere(self, expected, passes=2):
        """Upload and crawl; then iCloud, the local files and the sync state must all match *expected*."""
        for _ in range(passes):
            self.engine.sync_dirty_entries()
            self.crawl()
        self.assertEqual(self.cloud.tree(), expected)
        self.assertEqual(self.local(), expected)
        self.assertEqual([entry["path"] for entry in self.state.list_entries()], sorted(expected))
        self.assertEqual(self.state.list_dirty_entries(), [])


class SimilarNamesTests(CloudTestCase):
    """What is done to a folder must not touch one whose name only looks like it to SQL's LIKE."""

    PAIRS = (("my_notes", "my-notes"), ("Docs", "docs"), ("100%", "100 euro"))

    def each_pair(self):
        for name, similar in self.PAIRS:
            with self.subTest(name=name):
                self.have("/%s/" % name, "/%s/a" % name, "/%s/" % similar, "/%s/a" % similar, "/%s/b" % similar)
                self.write("/%s/a" % similar, b"edited")
                self.write("/%s/new" % similar, b"new")
                yield "/" + name, "/" + similar
                expected = {
                    "/" + similar: None, "/%s/a" % similar: b"edited",
                    "/%s/b" % similar: b"/%s/b" % similar.encode(), "/%s/new" % similar: b"new",
                }
                self.assert_everywhere({**self.kept, **expected})
                for path in ("/" + similar, *self.kept):
                    if path.count("/") == 1:
                        self.remove(path)
                self.assert_everywhere({})

    def test_deleted(self):
        self.kept = {}
        for path, _similar in self.each_pair():
            self.remove(path)

    def test_moved_to_the_trash(self):
        self.kept = {}
        for path, _similar in self.each_pair():
            self.trash(path)

    def test_renamed(self):
        for path, _similar in self.each_pair():
            self.kept = {"/z": None, "/z/a": path.encode() + b"/a"}
            self.rename(path, "/z")

    def test_renamed_on_icloud(self):
        for path, _similar in self.each_pair():
            self.kept = {"/z": None, "/z/a": path.encode() + b"/a"}
            self.cloud.items[self.cloud.find(path)]["name"] = "z"
            self.crawl()

    def test_deleted_on_icloud(self):
        self.kept = {}
        for path, _similar in self.each_pair():
            self.cloud.items[self.cloud.find(path)]["parent"] = TRASH_PARENT_ID
            self.crawl()


if __name__ == "__main__":
    unittest.main()
