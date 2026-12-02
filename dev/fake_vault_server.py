"""Run the workbench server on this computer against a pretend GitHub holding a copy of the vault.

Nothing reaches the real GitHub or any model: saves land in the pretend copy, which is thrown
away when this stops, and Claude answers with a canned demo reply. For trying the workbench
through the server end to end.

    python dev/fake_vault_server.py C:/Users/nessp/Cammina-Vault [port]

Then open http://127.0.0.1:<port>/ (default 8790).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import uvicorn  # noqa: E402
from fake_github import TOKEN, FakeGitHub  # noqa: E402

from workbench_server.app import create_app  # noqa: E402
from workbench_server.config import Settings  # noqa: E402
from workbench_server.github import GitHub  # noqa: E402

MAX_BYTES = 20_000_000


def load(vault: Path) -> FakeGitHub:
    listed = subprocess.run(["git", "ls-files"], cwd=vault, capture_output=True, text=True,
                            encoding="utf-8").stdout.splitlines()
    files = {}
    for rel in listed:
        f = vault / rel
        if f.is_file() and f.stat().st_size <= MAX_BYTES:
            files[rel] = f.read_bytes()
    fake = FakeGitHub(repo="Cammina-test/vault-copy", branch="master")
    fake.commit_files(files, "copy of the local vault")
    print(f"pretend GitHub holds {len(files)} files from {vault}")
    return fake


def main() -> None:
    vault = Path(sys.argv[1] if len(sys.argv) > 1 else "C:/Users/nessp/Cammina-Vault")
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8790
    fake = load(vault)
    _server, url = fake.serve()
    data = ROOT / "data"
    settings = Settings(auth="local", local_user="dev@cammina.test", github_token=TOKEN, github_repo=fake.repo,
                        github_branch=fake.branch, github_api=url, head_cache_seconds=0,
                        claude_engine="demo", models={"claude-sonnet-5-5": "demo-sonnet",
                                                      "claude-opus-5-5": "demo-opus",
                                                      "claude-sonnet-4-6": "demo-sonnet-4-6"},
                        db_path=data / "dev-records.sqlite")
    app = create_app(settings, gh=GitHub(fake.repo, TOKEN, url))
    app.state.fake_github = fake
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
