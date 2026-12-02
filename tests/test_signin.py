"""Nothing works without a verified sign-in, and the development mode only answers this computer."""

from __future__ import annotations

import pytest
from conftest import ORIGIN, SAVER, signed
from fake_access import new_key
from fastapi.testclient import TestClient

ROUTES = [("get", "/api/me", None), ("get", "/api/vault/file?path=04-checks/CHECK-existing.md", None),
          ("get", "/api/vault/list?folder=04-checks", None), ("get", "/api/vault/head", None),
          ("post", "/api/vault/save", {"message": "x", "files": [{"path": "04-checks/a.md", "text": "a"}]}),
          ("post", "/api/claude/messages", {"model": "claude-sonnet-5-5", "max_tokens": 10,
                                            "messages": [{"role": "user", "content": "hi"}]})]


@pytest.mark.parametrize("method,url,body", ROUTES)
def test_every_route_refuses_a_request_with_no_sign_in(client, method, url, body):
    r = getattr(client, method)(url, json=body, headers={"Origin": ORIGIN}) if body else \
        getattr(client, method)(url)
    assert r.status_code == 401
    assert r.json() == {"error": "not signed in"}


@pytest.mark.parametrize("method,url,body", ROUTES)
def test_a_forged_token_is_refused(client, access, method, url, body):
    forged = access.token(SAVER, key=new_key())             # right shape, signed by someone else
    headers = {"Cf-Access-Jwt-Assertion": forged, "Origin": ORIGIN}
    r = getattr(client, method)(url, json=body, headers=headers) if body else \
        getattr(client, method)(url, headers=headers)
    assert r.status_code == 401


def test_wrong_application_and_expired_tokens_are_refused(client, access):
    for token in (access.token(SAVER, aud="another-app"), access.token(SAVER, expires_in=-3600),
                  access.token(None)):
        r = client.get("/api/me", headers={"Cf-Access-Jwt-Assertion": token})
        assert r.status_code == 401


def test_the_page_needs_a_sign_in_too(make_app, tmp_path, access):
    page = tmp_path / "wb.html"
    page.write_text("<html>workbench</html>", encoding="utf-8")
    c = TestClient(make_app(page_path=page))
    assert c.get("/").status_code == 401
    r = c.get("/", headers=signed(access))
    assert r.status_code == 200 and "workbench" in r.text


def test_health_needs_no_sign_in_and_says_nothing(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json() == {"ok": True}


def test_me_reports_who_and_whether_they_can_save(client, access):
    assert client.get("/api/me", headers=signed(access)).json()["can_save"] is True
    viewer = client.get("/api/me", headers=signed(access, "viewer@example.com")).json()
    assert viewer["email"] == "viewer@example.com" and viewer["can_save"] is False


def test_local_mode_answers_only_this_computer(make_app):
    app = make_app(auth="local", local_user="dev@example.com")
    assert TestClient(app, client=("203.0.113.5", 5000)).get("/api/me").status_code == 403
    r = TestClient(app, client=("127.0.0.1", 5000)).get("/api/me")
    assert r.status_code == 200 and r.json()["email"] == "dev@example.com"


def test_access_mode_will_not_start_without_its_settings(make_app):
    with pytest.raises(ValueError):
        make_app(origin="")
    with pytest.raises(ValueError):
        make_app(auth="local", local_user="")
    with pytest.raises(ValueError):
        make_app(auth="none")


def test_the_demo_claude_mode_is_refused_on_a_signed_in_server():
    from workbench_server.claude import DemoEngine, engine_from_settings
    from workbench_server.config import Settings
    with pytest.raises(ValueError):
        engine_from_settings(Settings(auth="access", claude_engine="demo"))
    assert isinstance(engine_from_settings(Settings(auth="local", claude_engine="demo")), DemoEngine)
