"""The few GitHub calls the workbench needs. Standard library only.

Reads use the git data API (branch head, recursive tree, blobs). A save is ONE commit: a tree
built on the branch head, a commit whose parent is that head, and a ref update that GitHub
refuses unless it fast-forwards. The old workbench wrote one commit per file, so a save that
failed halfway left a partial set. This cannot.

The token is passed in, never stored on disk, logged, or put in an error message.

Adapted from Peter Clarke's Vault Store (`camminia-model/V2/01-Vault-Store/vaultstore/vault/github.py`);
`commit` now records the signed-in person as the author.
"""

from __future__ import annotations

import base64
import hashlib
import json
import urllib.error
import urllib.request
from dataclasses import dataclass

TIMEOUT = 60


class GitHubError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class Conflict(GitHubError):
    """The branch moved after the save was prepared: nothing was written."""


def blob_sha(data: bytes) -> str:
    """Git's blob id for these bytes, as the tree API reports it."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


@dataclass(frozen=True)
class Head:
    commit: str
    tree: str


def explain(status: int, message: str) -> str:
    """GitHub's reply in words someone running the server can act on. Never includes the token."""
    m = message or f"GitHub {status}"
    if status == 401 or "bad credentials" in m.lower():
        return "GitHub rejected the server's key. The GITHUB_TOKEN setting needs a current key."
    if status == 403 and "rate limit" in m.lower():
        return "GitHub's rate limit was reached. Wait a few minutes and try again."
    if status == 403:
        return "The server's GitHub key can read the vault but is not allowed to write to it."
    if status == 404:
        return "GitHub says Not Found: the repository name is wrong, or the server's key has no access to it."
    return f"GitHub {status}: {m}"


class GitHub:
    def __init__(self, repo: str, token: str | None, api: str = "https://api.github.com"):
        if not repo or repo.count("/") != 1:
            raise GitHubError(f"repository must be owner/name, not {repo!r}")
        self.repo, self.api = repo, api.rstrip("/")
        self._token = token

    def __repr__(self) -> str:                      # never show the token
        return f"GitHub({self.repo!r})"

    def _request(self, method: str, path: str, body: dict | None = None):
        url = f"{self.api}/repos/{self.repo}{path}"
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                   "User-Agent": "cammina-workbench"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                payload = resp.read()
        except urllib.error.HTTPError as exc:
            try:
                message = json.loads(exc.read() or b"{}").get("message", "")
            except (json.JSONDecodeError, OSError):
                message = ""
            if exc.code == 422 and "fast forward" in message.lower():
                raise Conflict("The vault changed on GitHub during the save, so nothing was written.", 422) from None
            raise GitHubError(explain(exc.code, message), exc.code) from None
        except urllib.error.URLError as exc:
            raise GitHubError(f"GitHub could not be reached ({exc.reason}).") from None
        return json.loads(payload or b"null")

    # --- reading ---------------------------------------------------------------------

    def head(self, branch: str) -> Head:
        data = self._request("GET", f"/branches/{branch}")
        return Head(data["commit"]["sha"], data["commit"]["commit"]["tree"]["sha"])

    def tree(self, tree_sha: str) -> dict[str, str]:
        """{path: blob sha} for every file in the tree."""
        data = self._request("GET", f"/git/trees/{tree_sha}?recursive=1")
        if data.get("truncated"):
            raise GitHubError("the vault's file list is too large for one request")
        return {e["path"]: e["sha"] for e in data["tree"] if e["type"] == "blob"}

    def blob(self, sha: str) -> bytes:
        data = self._request("GET", f"/git/blobs/{sha}")
        return base64.b64decode(data["content"]) if data.get("encoding") == "base64" else data["content"].encode()

    # --- writing -------------------------------------------------------------------------

    def commit(self, branch: str, base: Head, files: dict[str, str], message: str,
               author: dict[str, str] | None = None) -> str:
        """Write every file in one commit on top of `base`. Refused (Conflict) if the branch moved."""
        if not files:
            raise GitHubError("nothing to write")
        tree = self._request("POST", "/git/trees", {
            "base_tree": base.tree,
            "tree": [{"path": p, "mode": "100644", "type": "blob", "content": t} for p, t in sorted(files.items())]})
        body = {"message": message, "tree": tree["sha"], "parents": [base.commit]}
        if author:
            body["author"] = author
        commit = self._request("POST", "/git/commits", body)
        self._request("PATCH", f"/git/refs/heads/{branch}", {"sha": commit["sha"], "force": False})
        return commit["sha"]
