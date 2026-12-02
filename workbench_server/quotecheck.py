"""The vault's quote check, run before every save.

A port of the vault's own `_scripts/verify_quotes.py`, which runs as a pre-commit hook on a
local machine. Saves through GitHub's API never run that hook, so the server runs the same
logic on the vault as it would be after the save. It works on a `Snapshot` instead of files on
disk; the rules are unchanged. `tests/test_quotecheck_parity.py` runs both on the same vault
and fails if they disagree.

For evidence queue items and checks it:
1. finds every account quote, a line like  > "text" (ACC-20260727-924-sec1; water; ...),
   and fails if the text is not word for word in that note's Evidence section;
2. finds every named reference (CHECK-..., EQ-..., EJC-..., PC-..., ACC-..., [[links]],
   backticked paths) and fails if nothing in the vault has that name;
3. compares any stated count ("58 quotes from 51 notes") with what the file really holds;
4. for quotes from published sources, checks them against a saved text copy at
   _captures/source-text/<queue_id>.txt (no copy is a warning, not a failure).
"""

from __future__ import annotations

import posixpath
import re

ACCOUNT_FOLDERS = ["00-inbox", "01-classified", "02-candidate-new", "03-promoted"]
WATCHED = ["04-evidence-queue", "04-checks"]
SKIP_DIRS = {".git", "__pycache__", "node_modules"}

ACC_QUOTE = re.compile(r'^>\s*"(.*)"\s*\((ACC-\d{8}-\d+(?:-[a-z0-9]+)*)[;)]')
REF = re.compile(r"`((?:CHECK|EQ|EJC|PC|DG|TEST)-[A-Za-z0-9._-]+|ACC-\d{8}-\d+(?:-[a-z0-9]+)*)`")
PATH_REF = re.compile(r"`((?:0\d-[a-z-]+|_[a-z-]+)/[^`\s]+)`")
WIKI = re.compile(r"\[\[([^\]|#]+)")
COUNT = re.compile(r"(\d+) quotes from (\d+) notes")


def watched(path: str) -> bool:
    return path.endswith(".md") and path.split("/")[0] in WATCHED


def newlines(s: str) -> str:
    """What reading a file in Python's text mode does to line endings."""
    return s.replace("\r\n", "\n").replace("\r", "\n")


def norm(s: str) -> str:
    s = s.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    return " ".join(s.split())


class Index:
    """What the checker needs to know about the whole vault, built once per save."""

    def __init__(self, snap):
        self.snap = snap
        self.files = {p for p in snap.paths() if not any(part in SKIP_DIRS for part in p.split("/"))}
        self.dirs = set()
        for p in self.files:
            parts = p.split("/")
            for i in range(1, len(parts)):
                self.dirs.add("/".join(parts[:i]))
        self.names = set()
        for p in self.files:
            base = posixpath.basename(p)
            self.names.add(posixpath.splitext(base)[0])
            self.names.add(base)                  # file names only, as the script's os.walk index

    def find_account(self, acc_id: str) -> list[str]:
        for folder in ACCOUNT_FOLDERS:
            hits = sorted(p for p in self.files
                          if posixpath.dirname(p) == folder and posixpath.basename(p).startswith(acc_id)
                          and p.endswith(".md"))
            if hits:
                return hits
        return []

    def exists(self, ref: str) -> bool:
        if ref in self.names:
            return True
        if ref.startswith("ACC-"):
            return bool(self.find_account(ref))
        return any(n.startswith(ref) for n in self.names) if ref.startswith("PC-") else False

    def path_exists(self, target: str) -> bool:
        target = target.rstrip("/")
        if target in self.files or target in self.dirs:
            return True
        parent, base = posixpath.split(target)
        for p in self.files | self.dirs:          # glob(target + "*"): siblings whose name starts with base
            if posixpath.dirname(p) == parent and posixpath.basename(p).startswith(base):
                return True
        return False

    def evidence_body(self, path: str) -> str | None:
        text = newlines(self.snap.read(path) or "")
        m = re.search(r"^## Evidence\s*\n(.*?)(^## |\Z)", text, re.S | re.M)
        return norm(m.group(1)) if m else None


def check_text(rel: str, text: str, index: Index) -> tuple[list[str], list[str], int]:
    """Failures, warnings and the number of verified account quotes for one file."""
    text = newlines(text)
    fails, warns = [], []
    lines = text.splitlines()

    verified = 0
    notes_cited = set()
    for n, line in enumerate(lines, 1):
        m = ACC_QUOTE.match(line.strip())
        if not m:
            continue
        quote, acc = m.groups()
        files = index.find_account(acc)
        if not files:
            fails.append(f"{rel}:{n}  no note found for {acc}")
            continue
        notes_cited.add(acc)
        bodies = [b for b in (index.evidence_body(f) for f in files) if b]
        if not bodies:
            fails.append(f"{rel}:{n}  {acc} has no Evidence section to check against")
        elif not any(norm(quote) in b for b in bodies):
            fails.append(f"{rel}:{n}  QUOTE NOT IN NOTE {acc}: {quote[:90]}")
        else:
            verified += 1

    for n, line in enumerate(lines, 1):
        if ACC_QUOTE.match(line.strip()):
            continue
        refs = set(REF.findall(line)) | set(WIKI.findall(line))
        for r in refs:
            r = r.strip().removesuffix(".md")
            if not index.exists(r):
                fails.append(f"{rel}:{n}  reference not found in vault: {r}")
        for p in PATH_REF.findall(line):
            target = p.rstrip(".,;:)")
            if "*" in target or "<" in target or "..." in target:
                continue
            if not index.path_exists(target):
                fails.append(f"{rel}:{n}  path not found: {target}")

    cm = COUNT.search(text)
    if cm:
        q, nn = int(cm.group(1)), int(cm.group(2))
        total = sum(1 for line in lines if ACC_QUOTE.match(line.strip()))
        if q != total:
            fails.append(f"{rel}  says {q} quotes but holds {total}")
        if nn != len(notes_cited):
            fails.append(f"{rel}  says {nn} notes but cites {len(notes_cited)} distinct notes")

    if rel.startswith("04-evidence-queue"):
        qid = re.search(r"^queue_id:\s*(\S+)", text, re.M)
        if qid and not notes_cited:
            copy_path = f"_captures/source-text/{qid.group(1)}.txt"
            body = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
            quotes = [m.group(1) for m in re.finditer(r'"([^"\n]*)"', body) if len(m.group(1)) >= 30]
            copy = index.snap.read(copy_path)
            if copy is not None:
                src = norm(newlines(copy))
                for q in quotes:
                    if norm(q).rstrip(".,;:") not in src:
                        fails.append(f"{rel}  QUOTE NOT IN SAVED SOURCE TEXT: {q[:90]}")
            elif quotes:
                warns.append(f"{rel}  UNVERIFIED: {len(quotes)} quoted passages and no saved source text at "
                             f"{copy_path}")
    return fails, warns, verified
