"""Reading the vault through the server."""

from __future__ import annotations

from conftest import signed

from workbench_server.github import blob_sha


def test_read_a_file_with_its_id(client, access, github):
    fake, _ = github
    r = client.get("/api/vault/file?path=04-checks/CHECK-existing.md", headers=signed(access))
    assert r.status_code == 200
    text = fake.files()["04-checks/CHECK-existing.md"]
    assert r.json() == {"path": "04-checks/CHECK-existing.md", "text": text, "sha": blob_sha(text.encode())}


def test_a_missing_file_is_404(client, access):
    assert client.get("/api/vault/file?path=04-checks/nope.md", headers=signed(access)).status_code == 404


def test_hidden_and_escaping_paths_cannot_be_read(client, access):
    for path in (".github/workflows/ci.yml", "../x", "/etc/passwd", "04-checks/../.github/x"):
        assert client.get(f"/api/vault/file?path={path}", headers=signed(access)).status_code == 400


def test_list_a_folder_with_text(client, access, github):
    fake, _ = github
    r = client.get("/api/vault/list?folder=04-checks&text=true", headers=signed(access))
    assert r.status_code == 200
    entries = {e["name"]: e for e in r.json()["entries"]}
    assert set(entries) == {"CHECK-existing.md", "CHECK-old-problem.md"}
    assert entries["CHECK-existing.md"]["text"] == fake.files()["04-checks/CHECK-existing.md"]


def test_list_the_top_shows_folders(client, access):
    r = client.get("/api/vault/list", headers=signed(access))
    names = {e["name"]: e["type"] for e in r.json()["entries"]}
    assert names["04-checks"] == "dir" and names["_taxonomy"] == "dir"


def test_a_save_is_visible_to_the_next_read(client, access):
    client.post("/api/vault/save", headers=signed(access),
                json={"message": "m", "files": [{"path": "04-checks/CHECK-existing.md",
                                                  "text": "# Existing check\n\nShorter now.\n"}]})
    r = client.get("/api/vault/file?path=04-checks/CHECK-existing.md", headers=signed(access))
    assert r.json()["text"] == "# Existing check\n\nShorter now.\n"


def test_blobs_are_fetched_once(client, access, github):
    fake, _ = github
    for _ in range(3):
        client.get("/api/vault/file?path=04-checks/CHECK-existing.md", headers=signed(access))
    assert sum(1 for m, p in fake.requests if "/git/blobs/" in p) == 1


def test_contents_answers_a_file_or_a_folder(client, access):
    f = client.get("/api/vault/contents?path=04-checks/CHECK-existing.md", headers=signed(access)).json()
    assert f["type"] == "file" and f["text"].startswith("---")
    d = client.get("/api/vault/contents?path=04-checks", headers=signed(access)).json()
    assert d["type"] == "dir" and {e["name"] for e in d["entries"]} == {"CHECK-existing.md", "CHECK-old-problem.md"}
    assert client.get("/api/vault/contents?path=nowhere", headers=signed(access)).status_code == 404
    assert client.get("/api/vault/contents?path=.github", headers=signed(access)).status_code == 400


def test_tree_lists_every_file_except_hidden_ones(client, access):
    paths = {f["path"] for f in client.get("/api/vault/tree", headers=signed(access)).json()["files"]}
    assert "04-checks/CHECK-existing.md" in paths and "_tools/cammina-workbench.html" in paths
    assert not any(p.startswith(".github") for p in paths)


def test_the_page_comes_from_the_vault_with_the_bridge_loaded_first(client, access, github):
    fake, _ = github
    fake.commit_files({"_tools/cammina-workbench.html":
                       "<!DOCTYPE html><html><head><meta charset='UTF-8'><script src='x.js'></script></head>"
                       "<body>wb</body></html>"}, "page")
    html = client.get("/", headers=signed(access)).text
    assert html.index('<script src="/bridge.js"></script>') < html.index("x.js")
    js = client.get("/bridge.js", headers=signed(access))
    assert js.status_code == 200 and "CAMMINA_SERVER" in js.text
    assert client.get("/bridge.js").status_code == 401
