"""Verify that evidence notes and checks only say what the vault can back up.

    python -I _scripts/verify_quotes.py --staged        files staged for commit
    python -I _scripts/verify_quotes.py FILE [FILE ...]  named files
    python -I _scripts/verify_quotes.py --all           every evidence note and check

Looks at files in 04-evidence-queue and 04-checks. For each one it:

1. Finds every account quote, a line like  > "text" (ACC-20260727-924-sec1; water; ...)
   and fails if the text is not word for word in that note's Evidence section.
2. Finds every named reference (CHECK-..., EQ-..., EJC-..., PC-..., ACC-..., [[links]],
   backticked paths) and fails if nothing in the vault has that name.
3. Compares any stated count ("58 quotes from 51 notes") with what the file really holds.
4. For quotes from published sources, checks them against a saved text copy at
   _captures/source-text/<queue_id>.txt. With no copy it prints UNVERIFIED, which is a
   warning and not a failure. Never save account text there, only published documents.

Exit code 1 if anything fails. This proves a quote is really in the note. It cannot prove
the sentence written about the quote is fair. A person still reads those.
"""

import glob
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
VAULT = os.path.dirname(HERE)
ACCOUNT_FOLDERS = ["00-inbox", "01-classified", "02-candidate-new", "03-promoted"]
WATCHED = ["04-evidence-queue", "04-checks"]
SKIP_DIRS = {".git", "__pycache__", "node_modules"}

ACC_QUOTE = re.compile(r'^>\s*"(.*)"\s*\((ACC-\d{8}-\d+(?:-[a-z0-9]+)*)[;)]')
REF = re.compile(r"`((?:CHECK|EQ|EJC|PC|DG|TEST)-[A-Za-z0-9._-]+|ACC-\d{8}-\d+(?:-[a-z0-9]+)*)`")
PATH_REF = re.compile(r"`((?:0\d-[a-z-]+|_[a-z-]+)/[^`\s]+)`")
WIKI = re.compile(r"\[\[([^\]|#]+)")
COUNT = re.compile(r"(\d+) quotes from (\d+) notes")
SOURCE_QUOTE = re.compile(r'"([^"\n]{30,})"')


def norm(s):
    s = s.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    return " ".join(s.split())


def build_index():
    names = set()
    for dirpath, dirs, files in os.walk(VAULT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            names.add(os.path.splitext(f)[0])
            names.add(f)
    return names


def find_account(acc_id):
    for folder in ACCOUNT_FOLDERS:
        hits = glob.glob(os.path.join(VAULT, folder, acc_id + "*.md"))
        if hits:
            return sorted(hits)
    return []


def evidence_body(path):
    text = open(path, encoding="utf-8", errors="replace").read()
    m = re.search(r"^## Evidence\s*\n(.*?)(^## |\Z)", text, re.S | re.M)
    return norm(m.group(1)) if m else None


def exists(ref, index):
    if ref in index:
        return True
    if ref.startswith("ACC-"):
        return bool(find_account(ref))
    return any(n.startswith(ref) for n in index) if ref.startswith("PC-") else False


def check_file(path, index):
    fails, warns = [], []
    rel = os.path.relpath(path, VAULT)
    text = open(path, encoding="utf-8", errors="replace").read()
    lines = text.splitlines()

    verified = 0
    notes_cited = set()
    in_front = False
    for n, line in enumerate(lines, 1):
        m = ACC_QUOTE.match(line.strip())
        if not m:
            continue
        quote, acc = m.groups()
        files = find_account(acc)
        if not files:
            fails.append(f"{rel}:{n}  no note found for {acc}")
            continue
        notes_cited.add(acc)
        bodies = [b for b in (evidence_body(f) for f in files) if b]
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
            if not exists(r, index):
                fails.append(f"{rel}:{n}  reference not found in vault: {r}")
        for p in PATH_REF.findall(line):
            target = p.rstrip(".,;:)")
            if "*" in target or "<" in target or "..." in target:
                continue
            if not (os.path.exists(os.path.join(VAULT, target)) or glob.glob(os.path.join(VAULT, target + "*"))):
                fails.append(f"{rel}:{n}  path not found: {target}")

    cm = COUNT.search(text)
    if cm:
        q, nn = int(cm.group(1)), int(cm.group(2))
        total = sum(1 for l in lines if ACC_QUOTE.match(l.strip()))
        if q != total:
            fails.append(f"{rel}  says {q} quotes but holds {total}")
        if nn != len(notes_cited):
            fails.append(f"{rel}  says {nn} notes but cites {len(notes_cited)} distinct notes")

    if rel.startswith("04-evidence-queue"):
        qid = re.search(r"^queue_id:\s*(\S+)", text, re.M)
        if qid and not notes_cited:
            copy = os.path.join(VAULT, "_captures", "source-text", qid.group(1) + ".txt")
            # Skip the front matter (its source_name is not a quote), take quotes as
            # open/close pairs in order, and ignore a closing full stop or comma that
            # ends the sentence in the note but not in the source.
            body = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
            quotes = [m.group(1) for m in re.finditer(r'"([^"\n]*)"', body)
                      if len(m.group(1)) >= 30]
            if os.path.exists(copy):
                src = norm(open(copy, encoding="utf-8", errors="replace").read())
                for q in quotes:
                    if norm(q).rstrip(".,;:") not in src:
                        fails.append(f"{rel}  QUOTE NOT IN SAVED SOURCE TEXT: {q[:90]}")
            elif quotes:
                warns.append(f"{rel}  UNVERIFIED: {len(quotes)} quoted passages and no saved source text at _captures/source-text/{qid.group(1)}.txt")
    return fails, warns, verified


def targets(args):
    if "--all" in args:
        out = []
        for folder in WATCHED:
            out += glob.glob(os.path.join(VAULT, folder, "*.md"))
        return sorted(out)
    if "--staged" in args:
        res = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"],
                             cwd=VAULT, capture_output=True, text=True)
        out = []
        for rel in res.stdout.splitlines():
            if rel.endswith(".md") and rel.split("/")[0] in WATCHED:
                out.append(os.path.join(VAULT, rel))
        return out
    return [os.path.abspath(a) for a in args if not a.startswith("--")]


def main():
    files = targets(sys.argv[1:])
    if not files:
        print("verify_quotes: nothing to check")
        return 0
    index = build_index()
    all_fails, all_warns, total = [], [], 0
    for f in files:
        fails, warns, v = check_file(f, index)
        all_fails += fails
        all_warns += warns
        total += v
    for w in all_warns:
        print("WARN ", w)
    for x in all_fails:
        print("FAIL ", x)
    print(f"verify_quotes: {len(files)} files, {total} account quotes verified, "
          f"{len(all_fails)} failures, {len(all_warns)} warnings")
    return 1 if all_fails else 0


if __name__ == "__main__":
    sys.exit(main())
