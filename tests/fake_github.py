"""Copied from Peter Clarke's Vault Store tests (camminia-model/V2/01-Vault-Store/tests/fake_github.py),
with a hook to simulate someone else saving mid-save, and the commit author kept.

An in-process stand-in for the GitHub REST calls the vault sync makes.

Commits, trees and blobs are real in the sense that matters: blob ids are git's,
a ref update that is not a fast-forward is refused with GitHub's 422, and the
token is checked. It never touches the network.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from workbench_server.github import blob_sha

TOKEN = "test-token-not-real"


class FakeGitHub:
    def __init__(self, repo: str = "owner/vault", branch: str = "master"):
        self.repo, self.branch = repo, branch
        self.blobs: dict[str, bytes] = {}
        self.trees: dict[str, dict[str, str]] = {}          # tree sha -> {path: blob sha}
        self.commits: dict[str, dict] = {}                 # commit sha -> {tree, parents, message}
        self.refs: dict[str, str] = {}
        self.requests: list[tuple[str, str]] = []
        self.before_patch = None                           # called once before the next ref update
        self.commit_files({}, "empty")

    # --- the repository -----------------------------------------------------------

    def _tree(self, files: dict[str, str]) -> str:
        sha = hashlib.sha1(json.dumps(sorted(files.items())).encode(), usedforsecurity=False).hexdigest()
        self.trees[sha] = dict(files)
        return sha

    def commit_files(self, changes: dict[str, str | bytes | None], message: str) -> str:
        """Commit directly (what someone else pushing looks like). None deletes a file."""
        parent = self.refs.get(self.branch)
        files = dict(self.trees[self.commits[parent]["tree"]]) if parent else {}
        for path, text in changes.items():
            if text is None:
                files.pop(path, None)
            else:
                data = text if isinstance(text, bytes) else text.encode("utf-8")
                self.blobs[blob_sha(data)] = data
                files[path] = blob_sha(data)
        tree = self._tree(files)
        sha = hashlib.sha1(f"{tree}{parent}{message}{len(self.commits)}".encode(), usedforsecurity=False).hexdigest()
        self.commits[sha] = {"tree": tree, "parents": [parent] if parent else [], "message": message}
        self.refs[self.branch] = sha
        return sha

    def load_folder(self, root: Path, message: str = "initial") -> str:
        return self.commit_files({p.relative_to(root).as_posix(): p.read_bytes()
                                  for p in root.rglob("*") if p.is_file()}, message)

    def files(self, ref: str | None = None) -> dict[str, str]:
        commit = self.commits[ref or self.refs[self.branch]]
        return {p: self.blobs[s].decode("utf-8", errors="replace") for p, s in self.trees[commit["tree"]].items()}

    # --- HTTP -----------------------------------------------------------------------

    def handle(self, method: str, path: str, body: dict | None, auth: str | None):
        self.requests.append((method, path))
        if auth != f"Bearer {TOKEN}":
            return 401, {"message": "Bad credentials"}
        prefix = f"/repos/{self.repo}"
        if not path.startswith(prefix):
            return 404, {"message": "Not Found"}
        path = path[len(prefix):]
        if method == "GET" and path.startswith("/branches/"):
            name = path.split("/", 2)[2]
            if name not in self.refs:
                return 404, {"message": "Branch not found"}
            sha = self.refs[name]
            return 200, {"commit": {"sha": sha, "commit": {"tree": {"sha": self.commits[sha]["tree"]}}}}
        if method == "GET" and path.startswith("/git/trees/"):
            tree = self.trees[path.split("/")[3].split("?")[0]]
            return 200, {"truncated": False, "tree": [{"path": p, "type": "blob", "sha": s} for p, s in tree.items()]}
        if method == "GET" and path.startswith("/git/blobs/"):
            return 200, {"encoding": "base64", "content": base64.b64encode(self.blobs[path.split("/")[3]]).decode()}
        if method == "GET" and path.startswith("/tarball/"):
            return 200, self._tarball(path.split("/")[2])
        if method == "POST" and path == "/git/trees":
            files = dict(self.trees[body["base_tree"]])
            for entry in body["tree"]:
                data = entry["content"].encode("utf-8")
                self.blobs[blob_sha(data)] = data
                files[entry["path"]] = blob_sha(data)
            return 201, {"sha": self._tree(files)}
        if method == "POST" and path == "/git/commits":
            sha = hashlib.sha1(json.dumps(body, sort_keys=True).encode(), usedforsecurity=False).hexdigest()
            self.commits[sha] = {"tree": body["tree"], "parents": body["parents"], "message": body["message"],
                                 "author": body.get("author")}
            return 201, {"sha": sha}
        if method == "PATCH" and path.startswith("/git/refs/heads/"):
            name = path.split("/", 4)[4]
            if self.before_patch:
                hook, self.before_patch = self.before_patch, None
                hook()
            if self.commits[body["sha"]]["parents"] != [self.refs[name]] and not body.get("force"):
                return 422, {"message": "Update is not a fast forward"}
            self.refs[name] = body["sha"]
            return 200, {"object": {"sha": body["sha"]}}
        return 404, {"message": "Not Found"}

    def _tarball(self, ref: str) -> bytes:
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
            for path, sha in sorted(self.trees[self.commits[ref]["tree"]].items()):
                data = self.blobs[sha]
                info = tarfile.TarInfo(f"owner-vault-{ref[:7]}/{path}")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return buffer.getvalue()

    # --- serving ----------------------------------------------------------------------

    def serve(self) -> tuple[ThreadingHTTPServer, str]:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _reply(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                status, payload = fake.handle(self.command, self.path, body, self.headers.get("Authorization"))
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = _reply

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server, f"http://127.0.0.1:{server.server_address[1]}"
