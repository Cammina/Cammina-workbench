"""Shared set-up: a fake GitHub holding a small vault, a fake Cloudflare Access, and the app."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fake_access import AUD, FakeAccess  # noqa: E402
from fake_github import TOKEN, FakeGitHub  # noqa: E402

from workbench_server.access import AccessVerifier  # noqa: E402
from workbench_server.app import create_app  # noqa: E402
from workbench_server.config import Settings  # noqa: E402
from workbench_server.github import GitHub  # noqa: E402

ORIGIN = "https://vault.test"
SAVER = "saver@example.com"
VIEWER = "viewer@example.com"

NOTE = """---
industry: water
source_type: social
status: reviewed
---
candidate_codes:
  - code: ST01
    name: "Linguistic Marker"

## Evidence
The customer said I was on hold for two hours and nobody called back.
"""

CHECK = """---
id: CHECK-existing
---
# Existing check

> "I was on hold for two hours" (ACC-20260101-001-sec1; water)
"""

OLD_PROBLEM = """---
id: CHECK-old-problem
---
# A check with an old problem

See `CHECK-missing` for more.
"""

SEED = {
    "_taxonomy/taxonomy.json": json.dumps({"signal_types": [{"code": "ST01"}, {"code": "ST02"}],
                                           "customer_circumstances": [{"code": "CF-01"}],
                                           "retired": [{"code": "TL-05"}]}),
    "_taxonomy/code-list.json": json.dumps([{"code": "ST01"}]),
    "_taxonomy/review-decisions.json": json.dumps({"decisions": []}),
    "01-classified/ACC-20260101-001-sec1.md": NOTE,
    "04-checks/CHECK-existing.md": CHECK,
    "04-checks/CHECK-old-problem.md": OLD_PROBLEM,
    "_tools/cammina-workbench.html": "<html>tool</html>",
    "_scripts/verify_quotes.py": "print('hook')",
    ".github/workflows/ci.yml": "on: push",
}


@pytest.fixture
def github():
    fake = FakeGitHub()
    fake.commit_files(dict(SEED), "seed")
    server, url = fake.serve()
    yield fake, url
    server.shutdown()


@pytest.fixture
def access():
    fake = FakeAccess()
    server = fake.serve()
    yield fake
    server.shutdown()


class Engine:
    """A stand-in for Claude that records what it was sent."""

    name = "fake"

    def __init__(self):
        self.calls = []
        self.fail = False

    def create(self, model_id, body):
        self.calls.append((model_id, body))
        if self.fail:
            raise RuntimeError("provider said: secret request text")
        return {"id": "msg_1", "type": "message", "role": "assistant", "model": model_id,
                "content": [{"type": "text", "text": "an answer"}],
                "usage": {"input_tokens": 100, "output_tokens": 50}}


@pytest.fixture
def engine():
    return Engine()


@pytest.fixture
def make_app(github, access, engine, tmp_path):
    fake_gh, url = github

    def build(**overrides):
        no_engine = overrides.pop("no_engine", False)
        base = dict(auth="access", access_team=access.team, access_aud=AUD, origin=ORIGIN,
                    save_allow=(SAVER,), github_token=TOKEN, github_repo=fake_gh.repo,
                    github_branch=fake_gh.branch, github_api=url, head_cache_seconds=0,
                    models={"claude-sonnet-5-5": "eu.anthropic.test-sonnet"}, max_tokens=16000,
                    daily_token_limit=1000, db_path=tmp_path / "records.sqlite")
        base.update(overrides)
        settings = Settings(**base)
        gh = GitHub(settings.github_repo, settings.github_token, settings.github_api)
        verifier = AccessVerifier(settings.access_team, settings.access_aud) if settings.auth == "access" else None
        app = create_app(settings, gh=gh, engine=None if no_engine else engine, verifier=verifier)
        return app

    return build


@pytest.fixture
def client(make_app):
    return TestClient(make_app())


def signed(access, email=SAVER, **extra):
    return {"Cf-Access-Jwt-Assertion": access.token(email), "Origin": ORIGIN, **extra}
