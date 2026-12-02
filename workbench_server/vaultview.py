"""The vault as it is on GitHub at one commit, with any files a save proposes laid on top.

A file's contents never change for a given blob id, so blobs are cached by id and fetched
once. The file list is cached by tree id. Only the branch head is asked for on each read,
and even that is reused for a few seconds.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict

from workbench_server.github import GitHub, Head, blob_sha


class BlobCache:
    """Blob id -> bytes, oldest dropped first once the total passes `max_bytes`."""

    def __init__(self, max_bytes: int = 100_000_000):
        self.max_bytes = max_bytes
        self._items: OrderedDict[str, bytes] = OrderedDict()
        self._size = 0
        self._lock = threading.Lock()

    def get(self, sha: str) -> bytes | None:
        with self._lock:
            data = self._items.get(sha)
            if data is not None:
                self._items.move_to_end(sha)
            return data

    def put(self, sha: str, data: bytes) -> None:
        with self._lock:
            if sha in self._items:
                return
            self._items[sha] = data
            self._size += len(data)
            while self._size > self.max_bytes and self._items:
                _, old = self._items.popitem(last=False)
                self._size -= len(old)


class Vault:
    """Reads the vault through one GitHub client, with caches shared by every request."""

    def __init__(self, gh: GitHub, branch: str, head_cache_seconds: float = 5.0):
        self.gh, self.branch = gh, branch
        self.head_cache_seconds = head_cache_seconds
        self.blobs = BlobCache()
        self._trees: dict[str, dict[str, str]] = {}
        self._head: tuple[float, Head] | None = None
        self._lock = threading.Lock()

    def head(self, fresh: bool = False) -> Head:
        with self._lock:
            if not fresh and self._head and time.monotonic() - self._head[0] < self.head_cache_seconds:
                return self._head[1]
        head = self.gh.head(self.branch)
        with self._lock:
            self._head = (time.monotonic(), head)
        return head

    def forget_head(self) -> None:
        with self._lock:
            self._head = None

    def tree(self, head: Head) -> dict[str, str]:
        with self._lock:
            tree = self._trees.get(head.tree)
        if tree is None:
            tree = self.gh.tree(head.tree)
            with self._lock:
                if len(self._trees) > 20:
                    self._trees.clear()
                self._trees[head.tree] = tree
        return tree

    def blob(self, sha: str) -> bytes:
        data = self.blobs.get(sha)
        if data is None:
            data = self.gh.blob(sha)
            self.blobs.put(sha, data)
        return data

    def snapshot(self, fresh: bool = False) -> Snapshot:
        head = self.head(fresh)
        return Snapshot(self, head, self.tree(head))


class Snapshot:
    """The vault at one commit. `overlay` holds proposed files that are not saved yet."""

    def __init__(self, vault: Vault, head: Head, tree: dict[str, str]):
        self.vault, self.head = vault, head
        self._tree = tree
        self.overlay: dict[str, str] = {}

    def with_overlay(self, files: dict[str, str]) -> Snapshot:
        other = Snapshot(self.vault, self.head, self._tree)
        other.overlay = dict(files)
        return other

    def paths(self) -> set[str]:
        return set(self._tree) | set(self.overlay)

    def sha(self, path: str) -> str | None:
        """The blob id the vault holds for `path` now, ignoring the overlay."""
        return self._tree.get(path)

    def read(self, path: str) -> str | None:
        if path in self.overlay:
            return self.overlay[path]
        sha = self._tree.get(path)
        if sha is None:
            return None
        return self.vault.blob(sha).decode("utf-8", errors="replace")

    def read_saved(self, path: str) -> str | None:
        """The file as GitHub holds it, ignoring the overlay."""
        sha = self._tree.get(path)
        return None if sha is None else self.vault.blob(sha).decode("utf-8", errors="replace")

    def listing(self, folder: str) -> list[dict]:
        """The files and folders directly inside `folder` ('' for the top)."""
        prefix = folder.strip("/") + "/" if folder.strip("/") else ""
        files, dirs = {}, set()
        for path, sha in self._tree.items():
            if not path.startswith(prefix):
                continue
            rest = path[len(prefix):]
            if "/" in rest:
                dirs.add(rest.split("/", 1)[0])
            else:
                files[rest] = sha
        out = [{"name": d, "path": prefix + d, "type": "dir"} for d in sorted(dirs)]
        out += [{"name": n, "path": prefix + n, "type": "file", "sha": s} for n, s in sorted(files.items())]
        return out


def text_sha(text: str) -> str:
    return blob_sha(text.encode("utf-8"))
