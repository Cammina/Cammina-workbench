"""The web service: the workbench page, vault reads and saves, and Claude.

Every route except /health needs a verified sign-in. Saving also needs the person to be on
the save list. Requests that change anything must come from the workbench's own page (the
Origin header) and be JSON, so another website cannot make a signed-in browser save.

Run it:  uvicorn workbench_server.app:app   (settings from the environment; see README)
"""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from workbench_server import rules
from workbench_server.access import AccessDenied, AccessVerifier, Identity, identity_from_headers
from workbench_server.checks import Checker
from workbench_server.claude import ClaudeRefused, ClaudeRoute, Engine, engine_from_settings
from workbench_server.config import Settings, from_env
from workbench_server.github import Conflict, GitHub, GitHubError
from workbench_server.records import Records
from workbench_server.vaultview import Vault, text_sha

STATIC = Path(__file__).resolve().parent / "static"
BRIDGE_TAG = '<script src="/bridge.js"></script>'
SAVE_ATTEMPTS = 3


def inject_bridge(html: str) -> str:
    """Put the bridge first in <head>, before the page's own scripts can run."""
    m = re.search(r"<head[^>]*>", html, re.I)
    if m:
        return html[:m.end()] + "\n" + BRIDGE_TAG + html[m.end():]
    return BRIDGE_TAG + "\n" + html
MAX_LIST_TEXT_FILES = 3000
MAX_MESSAGE_CHARS = 500


def _loopback(host: str | None) -> bool:
    try:
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return False


def create_app(settings: Settings | None = None, *, gh: GitHub | None = None, engine: Engine | None = None,
               verifier: AccessVerifier | None = None) -> FastAPI:
    settings = settings or from_env()
    if settings.auth not in ("access", "local"):
        raise ValueError("WORKBENCH_AUTH must be 'access' or 'local'")
    if settings.auth == "local" and not settings.local_user:
        raise ValueError("WORKBENCH_AUTH=local needs WORKBENCH_LOCAL_USER")
    if settings.auth == "access":
        verifier = verifier or AccessVerifier(settings.access_team, settings.access_aud)
        if not settings.origin:
            raise ValueError("WORKBENCH_AUTH=access needs WORKBENCH_ORIGIN, the site's address")

    gh = gh or GitHub(settings.github_repo, settings.github_token, settings.github_api)
    vault = Vault(gh, settings.github_branch, settings.head_cache_seconds)
    records = Records(settings.db_path)
    claude = ClaudeRoute(settings, engine if engine is not None else engine_from_settings(settings), records)

    app = FastAPI(title="Cammina workbench", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings, app.state.records, app.state.vault = settings, records, vault

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    # --- who is asking ---------------------------------------------------------------

    def identity(request: Request) -> Identity:
        if settings.auth == "local":
            if not _loopback(request.client.host if request.client else None):
                raise HTTPException(403, "This development server only answers this computer.")
            return Identity(settings.local_user)
        try:
            return identity_from_headers(request.headers, verifier)
        except AccessDenied as exc:
            raise HTTPException(401, str(exc)) from None

    def can_save(who: Identity) -> bool:
        if settings.auth == "local":
            return True
        return who.email in settings.save_allow

    def same_site_json(request: Request) -> None:
        """Refuse a change that did not come from the workbench's own page."""
        origin = (request.headers.get("origin") or "").rstrip("/")
        if settings.auth == "local":
            ok = origin.startswith(("http://127.0.0.1:", "http://localhost:", "http://[::1]:"))
        else:
            ok = origin == settings.origin
        if not ok:
            raise HTTPException(403, "This request did not come from the workbench page.")
        if not (request.headers.get("content-type") or "").lower().startswith("application/json"):
            raise HTTPException(415, "Send JSON.")

    def github_error(exc: GitHubError) -> HTTPException:
        return HTTPException(502, str(exc))

    # --- routes ----------------------------------------------------------------------

    @app.get("/health")
    def health() -> dict:
        return {"ok": True}

    @app.get("/")
    def page(_who: Identity = Depends(identity)):
        """The workbench page, with the bridge loaded before anything else runs.

        By default the page is read from the vault itself (`_tools/cammina-workbench.html` on the
        server's branch), so the workbench keeps one copy and the server always serves the
        current build. `WORKBENCH_PAGE` points at a file on disk instead.
        """
        if settings.page_path:
            if not settings.page_path.is_file():
                raise HTTPException(503, "The workbench page is not configured on this server.")
            html = settings.page_path.read_text(encoding="utf-8")
        else:
            try:
                html = vault.snapshot().read(settings.page_vault_path)
            except GitHubError as exc:
                raise github_error(exc) from None
            if html is None:
                raise HTTPException(503, f"The vault has no {settings.page_vault_path}.")
        return HTMLResponse(inject_bridge(html), headers={"Cache-Control": "no-cache"})

    @app.get("/bridge.js")
    def bridge(_who: Identity = Depends(identity)):
        return FileResponse(STATIC / "bridge.js", media_type="text/javascript; charset=utf-8",
                            headers={"Cache-Control": "no-cache"})

    @app.get("/api/me")
    def me(who: Identity = Depends(identity)) -> dict:
        return {"email": who.email, "can_save": can_save(who), "claude": claude.engine is not None,
                "models": sorted(settings.models), "repo": settings.github_repo, "branch": settings.github_branch}

    @app.get("/api/vault/head")
    def head(_who: Identity = Depends(identity)) -> dict:
        try:
            return {"commit": vault.head().commit}
        except GitHubError as exc:
            raise github_error(exc) from None

    @app.get("/api/vault/file")
    def read_file(path: str, _who: Identity = Depends(identity)) -> dict:
        if not rules.readable(path):
            raise HTTPException(400, "That path cannot be read.")
        try:
            snap = vault.snapshot()
            text = snap.read(path)
        except GitHubError as exc:
            raise github_error(exc) from None
        if text is None:
            raise HTTPException(404, "not found")
        return {"path": path, "text": text, "sha": snap.sha(path)}

    @app.get("/api/vault/contents")
    def contents(path: str, _who: Identity = Depends(identity)) -> dict:
        """A file with its text, or a folder's listing: whichever `path` is."""
        if not rules.readable(path):
            raise HTTPException(400, "That path cannot be read.")
        try:
            snap = vault.snapshot()
            text = snap.read(path)
            if text is not None:
                return {"type": "file", "path": path, "text": text, "sha": snap.sha(path)}
            entries = snap.listing(path)
        except GitHubError as exc:
            raise github_error(exc) from None
        if not entries:
            raise HTTPException(404, "not found")
        return {"type": "dir", "path": path, "entries": entries}

    @app.get("/api/vault/tree")
    def tree(_who: Identity = Depends(identity)) -> dict:
        """Every file path in the vault with its id, hidden paths left out."""
        try:
            snap = vault.snapshot()
        except GitHubError as exc:
            raise github_error(exc) from None
        files = [{"path": p, "sha": snap.sha(p)} for p in sorted(snap.paths()) if rules.readable(p)]
        return {"commit": snap.head.commit, "files": files}

    @app.get("/api/vault/list")
    def list_folder(folder: str = "", text: bool = False, _who: Identity = Depends(identity)) -> dict:
        if folder and not rules.readable(folder):
            raise HTTPException(400, "That folder cannot be read.")
        try:
            snap = vault.snapshot()
            entries = snap.listing(folder)
            if text:
                files = [e for e in entries if e["type"] == "file"]
                if len(files) > MAX_LIST_TEXT_FILES:
                    raise HTTPException(400, f"Too many files to read at once ({len(files)}).")
                for e in files:
                    e["text"] = snap.read(e["path"])
        except GitHubError as exc:
            raise github_error(exc) from None
        return {"folder": folder, "commit": snap.head.commit, "entries": entries}

    @app.post("/api/vault/save")
    def save(body: dict[str, Any], request: Request, who: Identity = Depends(identity)) -> JSONResponse:
        same_site_json(request)
        if not can_save(who):
            raise HTTPException(403, "You can view the workbench but are not on the list of people who can save.")
        message = body.get("message")
        files = body.get("files")
        if not isinstance(message, str) or not message.strip() or len(message) > MAX_MESSAGE_CHARS:
            raise HTTPException(400, f"A save needs a message of up to {MAX_MESSAGE_CHARS} characters.")
        if not isinstance(files, list) or not files:
            raise HTTPException(400, "A save needs at least one file.")
        if len(files) > settings.max_files_per_save:
            raise HTTPException(400, f"At most {settings.max_files_per_save} files in one save.")

        wanted: dict[str, str] = {}
        expect: dict[str, str | None] = {}
        refused: dict[str, str] = {}
        for f in files:
            if not isinstance(f, dict):
                raise HTTPException(400, "Each file must be an object with a path and text.")
            path, text = f.get("path"), f.get("text")
            problem = rules.path_problem(path, settings)
            if problem:
                refused[str(path)] = problem
                continue
            if not isinstance(text, str):
                refused[path] = "no text given"
                continue
            if len(text.encode("utf-8")) > settings.max_file_bytes:
                refused[path] = f"larger than {settings.max_file_bytes} bytes"
                continue
            if path in wanted:
                refused[path] = "listed twice in one save"
                continue
            wanted[path] = text
            if "expect" in f:
                expect[path] = f["expect"]
        if refused:
            records.save(who.email, message, [{"path": p} for p in sorted(refused)], "refused:path")
            return JSONResponse({"error": "Some files cannot be saved. Nothing was written.", "refused": refused},
                                status_code=400)

        for _attempt in range(SAVE_ATTEMPTS):
            try:
                snap = vault.snapshot(fresh=True)
            except GitHubError as exc:
                raise github_error(exc) from None

            conflicts = {}
            for path in wanted:
                current = snap.sha(path)
                if path not in expect:
                    continue
                exp = expect[path]
                if exp == "new" and current is not None:
                    conflicts[path] = "this file already exists in the vault"
                elif exp not in (None, "new") and current != exp:
                    conflicts[path] = ("someone else changed this file after you opened it" if current
                                       else "this file was deleted after you opened it")
            if conflicts:
                records.save(who.email, message, [{"path": p} for p in sorted(conflicts)], "refused:conflict",
                             base_sha=snap.head.commit)
                return JSONResponse({"error": "Someone else saved first. Nothing was written. Reload and try "
                                              "again.", "conflicts": conflicts}, status_code=409)

            changed = {p: t for p, t in wanted.items() if snap.sha(p) != text_sha(t)}
            if not changed:
                return JSONResponse({"commit": None, "unchanged": True, "files": [
                    {"path": p, "sha": snap.sha(p)} for p in sorted(wanted)]})

            checker = Checker(snap, changed)
            try:
                blocking, existing = checker.run()
                warnings = checker.warnings()
            except GitHubError as exc:
                raise github_error(exc) from None
            if blocking:
                records.save(who.email, message, [{"path": p} for p in sorted(blocking)], "refused:checks",
                             base_sha=snap.head.commit)
                return JSONResponse({"error": "The vault's checks found problems. Nothing was written.",
                                     "problems": blocking, "already_there": existing}, status_code=422)

            full_message = f"{message.strip()}\n\nSaved by {who.email} through the Cammina workbench"
            author = {"name": who.email, "email": who.email}
            try:
                sha = gh.commit(settings.github_branch, snap.head, changed, full_message, author)
            except Conflict:
                continue                                 # someone saved other files meanwhile: check again
            except GitHubError as exc:
                raise github_error(exc) from None
            vault.forget_head()
            saved = [{"path": p, "sha": text_sha(t)} for p, t in sorted(changed.items())]
            records.save(who.email, message, saved, "saved", commit_sha=sha, base_sha=snap.head.commit)
            return JSONResponse({"commit": sha, "files": [{"path": p, "sha": text_sha(t)}
                                                          for p, t in sorted(wanted.items())],
                                 "changed": [f["path"] for f in saved],
                                 "warnings": warnings, "already_there": existing})

        raise HTTPException(409, "The vault kept changing during the save. Nothing was written. Try again.")

    @app.post("/api/claude/messages")
    def ask_claude(body: dict[str, Any], request: Request, who: Identity = Depends(identity)) -> dict:
        same_site_json(request)
        try:
            return claude.ask(who.email, body)
        except ClaudeRefused as exc:
            raise HTTPException(exc.status, str(exc)) from None

    return app


def _app_from_env() -> FastAPI:
    return create_app()


def __getattr__(name: str):                           # `uvicorn workbench_server.app:app` builds it on demand
    if name == "app":
        return _app_from_env()
    raise AttributeError(name)
