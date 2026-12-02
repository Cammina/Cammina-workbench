"""Saving: one commit, under the signed-in person's name, only into the vault's own folders,
never over someone else's change, and never past the vault's checks."""

from __future__ import annotations

import pytest
from conftest import ORIGIN, SAVER, VIEWER, signed
from fake_github import TOKEN

from workbench_server.github import blob_sha

NEW_CHECK = """---
id: CHECK-new
---
# New check

> "nobody called back" (ACC-20260101-001-sec1; water)

Related: `CHECK-existing`
"""


def save(client, access, files, email=SAVER, message="Add a check", **headers):
    h = {**signed(access, email), **headers}
    return client.post("/api/vault/save", json={"message": message, "files": files}, headers=h)


def test_several_files_are_saved_as_one_commit_by_the_signed_in_person(client, access, github):
    fake, _ = github
    before = len(fake.commits)
    r = save(client, access, [{"path": "04-checks/CHECK-new.md", "text": NEW_CHECK, "expect": "new"},
                              {"path": "_taxonomy/review-decisions.json", "text": '{"decisions": [1]}'}])
    assert r.status_code == 200, r.json()
    body = r.json()
    assert len(fake.commits) == before + 1                     # one commit, not one per file
    commit = fake.commits[body["commit"]]
    assert commit["author"] == {"name": SAVER, "email": SAVER}
    assert "Saved by saver@example.com" in commit["message"]
    files = fake.files()
    assert files["04-checks/CHECK-new.md"] == NEW_CHECK
    assert files["_taxonomy/review-decisions.json"] == '{"decisions": [1]}'
    assert {f["path"]: f["sha"] for f in body["files"]}["04-checks/CHECK-new.md"] == blob_sha(NEW_CHECK.encode())


def test_a_viewer_cannot_save(client, access, github):
    fake, _ = github
    before = dict(fake.refs)
    r = save(client, access, [{"path": "04-checks/CHECK-new.md", "text": NEW_CHECK}], email=VIEWER)
    assert r.status_code == 403
    assert fake.refs == before


@pytest.mark.parametrize("path", [
    "../outside.md", "/etc/passwd", "04-checks/../_scripts/verify_quotes.py", ".github/workflows/ci.yml",
    "_tools/cammina-workbench.html", "_scripts/verify_quotes.py", "04-checks/CHECK-x.py", "04-checks\\x.md",
    "CLAUDE.md", "04-checks/.hidden.md", "_taxonomy/taxonomy.json", "04-checksX/a.md", "", "04-checks//a.md"])
def test_nothing_outside_the_vault_folders_can_be_written(client, access, github, path):
    fake, _ = github
    before = dict(fake.refs)
    r = save(client, access, [{"path": "04-checks/CHECK-new.md", "text": NEW_CHECK},
                              {"path": path, "text": "x"}])
    assert r.status_code == 400
    assert "Nothing was written" in r.json()["error"]
    assert fake.refs == before                                 # not even the allowed file


def test_a_file_changed_by_someone_else_is_not_overwritten(client, access, github):
    fake, _ = github
    opened = fake.files()["04-checks/CHECK-existing.md"]
    opened_sha = blob_sha(opened.encode())
    fake.commit_files({"04-checks/CHECK-existing.md": opened + "\nTheir edit.\n"}, "someone else")
    before = dict(fake.refs)
    r = save(client, access, [{"path": "04-checks/CHECK-existing.md", "text": opened + "\nMy edit.\n",
                               "expect": opened_sha}])
    assert r.status_code == 409
    assert "someone else changed this file" in r.json()["conflicts"]["04-checks/CHECK-existing.md"]
    assert fake.refs == before
    assert "Their edit." in fake.files()["04-checks/CHECK-existing.md"]


def test_create_only_refuses_a_file_that_now_exists(client, access, github):
    r = save(client, access, [{"path": "04-checks/CHECK-existing.md", "text": NEW_CHECK, "expect": "new"}])
    assert r.status_code == 409


def test_someone_saving_other_files_mid_save_does_not_lose_either_change(client, access, github):
    fake, _ = github
    fake.before_patch = lambda: fake.commit_files({"04-checks/CHECK-theirs.md": "# Theirs\n"}, "someone else")
    r = save(client, access, [{"path": "04-checks/CHECK-new.md", "text": NEW_CHECK, "expect": "new"}])
    assert r.status_code == 200, r.json()
    files = fake.files()
    assert files["04-checks/CHECK-theirs.md"] == "# Theirs\n"
    assert files["04-checks/CHECK-new.md"] == NEW_CHECK


def test_saving_identical_text_writes_nothing(client, access, github):
    fake, _ = github
    before = dict(fake.refs)
    same = fake.files()["04-checks/CHECK-existing.md"]
    r = save(client, access, [{"path": "04-checks/CHECK-existing.md", "text": same}])
    assert r.status_code == 200 and r.json()["unchanged"] is True
    assert fake.refs == before


@pytest.mark.parametrize("path,text,expected", [
    ("04-checks/CHECK-bad.md", '# Bad\n\n> "words nobody said" (ACC-20260101-001-sec1; water)\n',
     "QUOTE NOT IN NOTE"),
    ("04-checks/CHECK-bad.md", "# Bad\n\nSee `CHECK-does-not-exist`.\n", "reference not found"),
    ("04-checks/CHECK-bad.md", "# Bad ${meta.industry}\n", "unrendered template"),
    ("_taxonomy/review-decisions.json", '{"decisions": [', "not valid JSON"),
    ("01-classified/ACC-20260102-002-sec1.md", "---\nindustry: water\nsource_type: social\nstatus: reviewed\n---\n"
     "codes:\n  - code: TL-05\n\n## Evidence\ntext\n", "retired code TL-05"),
    ("01-classified/ACC-20260102-002-sec1.md", "---\nindustry: water\n---\n\n## Evidence\ntext\n",
     "missing source_type"),
    ("01-classified/ACC-20260102-002-sec1.md", "---\nindustry: water\nsource_type: social\nstatus: reviewed\n---\n"
     "Agent Jemma said no.\n", "possible staff name"),
])
def test_a_failed_check_blocks_the_save(client, access, github, path, text, expected):
    fake, _ = github
    before = dict(fake.refs)
    r = save(client, access, [{"path": path, "text": text}])
    assert r.status_code == 422, r.json()
    problems = " ".join(sum(r.json()["problems"].values(), []))
    assert expected in problems
    assert fake.refs == before


def test_an_old_problem_does_not_block_editing_the_file(client, access, github):
    fake, _ = github
    old = fake.files()["04-checks/CHECK-old-problem.md"]
    r = save(client, access, [{"path": "04-checks/CHECK-old-problem.md", "text": "Intro line.\n" + old}])
    assert r.status_code == 200, r.json()
    assert "reference not found in vault: CHECK-missing" in " ".join(
        sum(r.json()["already_there"].values(), []))


def test_a_new_check_may_quote_a_note_saved_in_the_same_save(client, access):
    note = ("---\nindustry: water\nsource_type: social\nstatus: reviewed\n---\n\n## Evidence\n"
            "I gave up after the third call.\n")
    check = '# New\n\n> "I gave up after the third call" (ACC-20260103-003-sec1; water)\n'
    r = save(client, access, [{"path": "01-classified/ACC-20260103-003-sec1.md", "text": note},
                              {"path": "04-checks/CHECK-gave-up.md", "text": check}])
    assert r.status_code == 200, r.json()


@pytest.mark.parametrize("headers,status", [({"Origin": "https://evil.example"}, 403), ({"Origin": ""}, 403)])
def test_a_save_from_another_website_is_refused(client, access, github, headers, status):
    fake, _ = github
    before = dict(fake.refs)
    r = save(client, access, [{"path": "04-checks/CHECK-new.md", "text": NEW_CHECK}], **headers)
    assert r.status_code == status
    assert fake.refs == before


def test_a_save_that_is_not_json_is_refused(client, access):
    r = client.post("/api/vault/save", content='{"message":"x","files":[]}',
                    headers={**signed(access), "Content-Type": "text/plain"})
    assert r.status_code in (415, 422)


def test_every_save_attempt_is_recorded(make_app, access):
    from fastapi.testclient import TestClient
    app = make_app()
    c = TestClient(app)
    save(c, access, [{"path": "04-checks/CHECK-new.md", "text": NEW_CHECK}])
    save(c, access, [{"path": "_scripts/x.md", "text": "x"}])
    rows = app.state.records.rows("saves")
    assert [r["outcome"] for r in rows] == ["saved", "refused:path"]
    assert all(r["actor"] == SAVER for r in rows)
    assert NEW_CHECK not in str(rows)                           # paths and commits, not contents


def test_the_github_key_never_appears_in_any_reply(client, access, github):
    fake, url = github
    replies = [client.get("/api/me", headers=signed(access)),
               client.get("/api/vault/file?path=04-checks/CHECK-existing.md", headers=signed(access)),
               client.get("/api/vault/list?folder=04-checks&text=true", headers=signed(access)),
               save(client, access, [{"path": "04-checks/CHECK-new.md", "text": NEW_CHECK}]),
               save(client, access, [{"path": "../x", "text": "x"}])]
    for r in replies:
        assert TOKEN not in r.text and TOKEN not in str(r.headers)


def test_a_bad_github_key_gives_a_plain_error_without_the_key(make_app, access):
    from fastapi.testclient import TestClient
    c = TestClient(make_app(github_token="wrong-key-value"))
    r = c.get("/api/vault/file?path=04-checks/CHECK-existing.md", headers=signed(access))
    assert r.status_code == 502
    assert "rejected the server's key" in r.json()["error"]
    assert "wrong-key-value" not in r.text
