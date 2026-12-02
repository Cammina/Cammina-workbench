"""The server's quote check must agree with the vault's own `_scripts/verify_quotes.py`.

`tests/reference/verify_quotes.py` is a copy of the vault's script (taken 2 December 2026,
including that day's change to how published-source quotes are read). Both run on the same
small vault and must report the same failures and warnings. If the vault's script changes,
copy it here again and this test shows whether the port needs the same change.

With CAMMINA_VAULT set to a local clone of the vault, a second test compares the two across
every check and evidence queue item in the real vault.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from workbench_server import quotecheck

HERE = Path(__file__).resolve().parent

FILES = {
    "01-classified/ACC-20260101-001-sec1.md": "---\nindustry: water\n---\n\n## Evidence\n"
                                              "I was on “hold” for two hours.\nNobody rang back.\n\n## Notes\nx\n",
    "02-candidate-new/ACC-20260105-005-sec2.md": "---\n---\nNo evidence section here.\n",
    "04-checks/CHECK-good.md": '# Good\n\n> "I was on "hold" for two hours." (ACC-20260101-001-sec1; water)\n'
                               "See `CHECK-bad` and [[CHECK-good]] and `04-checks/CHECK-good.md`.\n"
                               "1 quotes from 1 notes\n",
    "04-checks/CHECK-bad.md": '# Bad\n\n> "never said" (ACC-20260101-001-sec1; water)\n'
                              '> "x" (ACC-20260109-009-sec1; water)\n'
                              '> "y" (ACC-20260105-005-sec2)\n'
                              "See `EQ-missing`, `PC-nothing`, [[nowhere]], `_captures/none/x.txt`, `07-events/*`.\n"
                              "5 quotes from 9 notes\n",
    "04-checks/CHECK-crlf.md": '# CRLF\r\n\r\n> "Nobody rang back." (ACC-20260101-001-sec1; water)\r\n',
    "04-evidence-queue/EQ-001.md": "---\nqueue_id: EQ-001\nsource_name: \"A long source name that is not a quote at all\"\n"
                                   "---\nThey wrote \"customers should be told about the help that exists for them.\"\n"
                                   "And \"this sentence is not in the source text anywhere at all\".\n",
    "04-evidence-queue/EQ-002.md": "---\nqueue_id: EQ-002\n---\n"
                                   "\"A quoted passage longer than thirty characters here.\"\n",
    "_captures/source-text/EQ-001.txt": "Customers should be told about the help that exists for them. More.",
    "07-events/2026-storm.md": "# event\n",
    "04-profile-cards/PC-low-income.md": "# card\n",
}


class FolderSnapshot:
    """The quote checker's view of a folder on disk."""

    def __init__(self, root: Path, paths: list[str] | None = None):
        self.root = root
        self._paths = paths if paths is not None else [
            p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()]

    def paths(self):
        return set(self._paths)

    def read(self, path):
        f = self.root / path
        return f.read_text(encoding="utf-8", errors="replace") if f.is_file() else None


def port_results(root: Path, files: list[str], paths: list[str] | None = None) -> tuple[set, set]:
    snap = FolderSnapshot(root, paths)
    index = quotecheck.Index(snap)
    fails, warns = set(), set()
    for rel in files:
        f, w, _ = quotecheck.check_text(rel, snap.read(rel), index)
        fails |= set(f)
        warns |= set(w)
    return fails, warns


def script_results(script: Path, args: list[str]) -> tuple[set, set]:
    out = subprocess.run([sys.executable, "-I", str(script), *args], capture_output=True, text=True,
                         encoding="utf-8")
    fails, warns = set(), set()
    for line in out.stdout.splitlines():
        if line.startswith("FAIL "):
            fails.add(line[5:].strip().replace("\\", "/"))
        elif line.startswith("WARN "):
            warns.add(line[5:].strip().replace("\\", "/"))
    return fails, warns


def test_port_agrees_with_the_vault_script(tmp_path):
    for rel, text in FILES.items():
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(text.encode("utf-8"))
    (tmp_path / "_scripts").mkdir()
    shutil.copy(HERE / "reference" / "verify_quotes.py", tmp_path / "_scripts" / "verify_quotes.py")
    (tmp_path / "_scripts" / "__init__.py").write_text("", encoding="utf-8")

    watched = sorted(p for p in FILES if quotecheck.watched(p))
    expected = script_results(tmp_path / "_scripts" / "verify_quotes.py", [str(tmp_path / p) for p in watched])
    got = port_results(tmp_path, watched)
    assert expected[0], "the fixture should produce failures"
    assert expected[1], "the fixture should produce warnings"
    assert got == expected


@pytest.mark.skipif(not os.environ.get("CAMMINA_VAULT"), reason="set CAMMINA_VAULT to a local vault clone")
def test_port_agrees_across_the_real_vault():
    root = Path(os.environ["CAMMINA_VAULT"])
    on_disk = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in quotecheck.SKIP_DIRS]
        on_disk += [Path(dirpath, f).relative_to(root).as_posix() for f in files]
    watched = sorted(p for p in on_disk if quotecheck.watched(p))
    expected = script_results(root / "_scripts" / "verify_quotes.py", ["--all"])
    got = port_results(root, watched, on_disk)
    assert got == expected
