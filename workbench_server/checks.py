"""The checks every save must pass before anything is written.

- Every Markdown file: no unrendered template text (the intake tool once wrote `${...}` into
  440 notes).
- Every JSON file: it must still be valid JSON.
- Evidence notes (00-inbox to 03-promoted): known, current codes; no staff names; the fields
  every note needs. Ported from `_scripts/bulk_ingest.py` through Peter Clarke's Vault Store
  (`vaultstore/vault/validate.py`).
- Evidence queue items and checks: the vault's quote check (`quotecheck.py`).

A save is blocked only by problems it adds. An existing file that already had a problem can
still be edited: its old problems come back as warnings, so nobody is locked out of fixing
an old note, and nothing new gets worse.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from workbench_server import quotecheck
from workbench_server.vaultview import Snapshot

ACCOUNT_FOLDERS = ("00-inbox", "01-classified", "02-candidate-new", "03-promoted")

NAME_LEAK = re.compile(r"\b[Aa]gent [A-Z][a-z]{2,}|\b[Aa]dvisor [A-Z][a-z]{2,}|staff member [A-Z][a-z]{2,}")
_CODE_LINE = re.compile(r"^\s+- code: (.+)$", re.MULTILINE)
EVIDENCE_REQUIRED = ("industry:", "source_type:", "status:")


def residue(text: str) -> list[str]:
    errs = []
    if "${" in text:
        errs.append("unrendered template text (${...})")
    if re.search(r"\bundefined\b", text):
        errs.append("literal 'undefined'")
    return errs


def _codes_in(obj, out: set[str]) -> None:
    if isinstance(obj, dict):
        if isinstance(obj.get("code"), str):
            out.add(obj["code"].strip())
        for v in obj.values():
            _codes_in(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _codes_in(v, out)


def _load_json(snap: Snapshot, path: str, default):
    try:
        text = snap.read_saved(path)
        return json.loads(text) if text else default
    except json.JSONDecodeError:
        return default


@dataclass
class Codes:
    ok: set[str] = field(default_factory=set)
    retired: set[str] = field(default_factory=set)


def load_codes(snap: Snapshot) -> Codes:
    """Current and retired codes, from the vault's own taxonomy files as saved on GitHub."""
    taxonomy = _load_json(snap, "_taxonomy/taxonomy.json", {})
    retired: set[str] = set()
    for key in ("retired", "ejcs_retired"):
        _codes_in(taxonomy.get(key, []) if isinstance(taxonomy, dict) else [], retired)
    ok: set[str] = set()
    if isinstance(taxonomy, dict):
        for key, value in taxonomy.items():
            if key not in ("retired", "ejcs_retired"):
                _codes_in(value, ok)
    _codes_in(_load_json(snap, "_taxonomy/code-list.json", []), ok)
    return Codes(ok - retired, retired)


def validate_note(text: str, codes: Codes) -> list[str]:
    """Every problem with an evidence note; an empty list means it may be written."""
    errs = residue(text)
    for m in _CODE_LINE.finditer(text):
        code = m.group(1).strip().strip('"').strip("'")
        if code.startswith("CAND-"):                 # a proposed parameter, marked as such in the note
            continue
        if code in codes.retired:
            errs.append(f"retired code {code}")
        elif codes.ok and code not in codes.ok:
            errs.append(f"unknown code {code}")
    for m in NAME_LEAK.finditer(text):
        errs.append(f"possible staff name: {m.group(0)}")
    body = text.replace("\r\n", "\n")
    front = body.split("\n---", 2)[0] if body.startswith("---") else ""
    for name in EVIDENCE_REQUIRED:
        if f"\n{name}" not in front:
            errs.append(f"missing {name.rstrip(':')}")
    return errs


def _is_evidence_note(path: str) -> bool:
    return path.endswith(".md") and path.split("/")[0] in ACCOUNT_FOLDERS and path.count("/") == 1


class Checker:
    """Runs every check on one proposed save, against the vault as it would be afterwards."""

    def __init__(self, snap: Snapshot, files: dict[str, str]):
        self.before = snap
        self.after = snap.with_overlay(files)
        self.files = files
        self._codes: Codes | None = None
        self._index_after: quotecheck.Index | None = None
        self._index_before: quotecheck.Index | None = None

    @property
    def codes(self) -> Codes:
        if self._codes is None:
            self._codes = load_codes(self.before)
        return self._codes

    def _problems(self, path: str, text: str, snap: Snapshot, which: str) -> list[str]:
        out: list[str] = []
        if path.endswith(".json"):
            try:
                json.loads(text)
            except json.JSONDecodeError as exc:
                out.append(f"not valid JSON (line {exc.lineno})")
            return out
        if _is_evidence_note(path):
            out += validate_note(text, self.codes)
        else:
            out += residue(text)
        if quotecheck.watched(path):
            index = self._index(which, snap)
            fails, _, _ = quotecheck.check_text(path, text, index)
            out += [f.split("  ", 1)[1] if "  " in f else f for f in fails]
        return out

    def _index(self, which: str, snap: Snapshot) -> quotecheck.Index:
        if which == "after":
            if self._index_after is None:
                self._index_after = quotecheck.Index(snap)
            return self._index_after
        if self._index_before is None:
            self._index_before = quotecheck.Index(snap)
        return self._index_before

    def run(self) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
        """({path: problems this save adds}, {path: problems the file already had})."""
        blocking: dict[str, list[str]] = {}
        existing: dict[str, list[str]] = {}
        for path, text in sorted(self.files.items()):
            now = self._problems(path, text, self.after, "after")
            if not now:
                continue
            old_text = self.before.read_saved(path)
            before = self._problems(path, old_text, self.before, "before") if old_text is not None else []
            added = [p for p in now if p not in before]
            kept = [p for p in now if p in before]
            if added:
                blocking[path] = added
            if kept:
                existing[path] = kept
        return blocking, existing

    def warnings(self) -> list[str]:
        """Quote-check warnings (no saved source text) for the files in this save."""
        out = []
        for path, text in sorted(self.files.items()):
            if quotecheck.watched(path):
                _, warns, _ = quotecheck.check_text(path, text, self._index("after", self.after))
                out += warns
        return out
