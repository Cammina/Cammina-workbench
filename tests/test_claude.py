"""Claude through the server: approved models only, known fields only, limits, and a record
of use that never holds the text."""

from __future__ import annotations

import pytest
from conftest import ORIGIN, SAVER, VIEWER, signed
from fastapi.testclient import TestClient

ASK = {"model": "claude-sonnet-5-5", "max_tokens": 500, "temperature": 0,
       "output_config": {"effort": "medium"},
       "messages": [{"role": "user", "content": "A private paragraph of client copy."}]}


def ask(client, access, body, email=SAVER, **headers):
    return client.post("/api/claude/messages", json=body, headers={**signed(access, email), **headers})


def test_the_request_goes_to_the_approved_model_and_the_reply_comes_back_unchanged(client, access, engine):
    r = ask(client, access, ASK)
    assert r.status_code == 200, r.json()
    assert r.json()["content"] == [{"type": "text", "text": "an answer"}]
    model_id, body = engine.calls[0]
    assert model_id == "eu.anthropic.test-sonnet"
    assert body["messages"] == ASK["messages"]


def test_viewers_can_use_claude_too(client, access):
    assert ask(client, access, ASK, email=VIEWER).status_code == 200


@pytest.mark.parametrize("change,status,words", [
    ({"model": "claude-opus-9"}, 400, "not approved"),
    ({"max_tokens": 999_999}, 400, "max_tokens"),
    ({"max_tokens": "lots"}, 400, "max_tokens"),
    ({"messages": []}, 400, "no messages"),
    ({"tools": [{"type": "web_fetch"}]}, 400, "not allowed: tools"),
    ({"metadata": {"user_id": "x"}}, 400, "not allowed: metadata"),
])
def test_requests_outside_the_rules_are_refused_before_reaching_claude(client, access, engine, change, status,
                                                                       words):
    r = ask(client, access, {**ASK, **change})
    assert r.status_code == status
    assert words in r.json()["error"]
    assert engine.calls == []


def test_the_daily_limit_stops_further_calls(client, access, engine):
    for _ in range(7):                                       # 150 tokens each; the limit is 1,000
        assert ask(client, access, ASK).status_code == 200
    r = ask(client, access, ASK)
    assert r.status_code == 429
    assert len(engine.calls) == 7
    assert ask(client, access, ASK, email=VIEWER).status_code == 200   # the limit is per person


def test_the_record_holds_who_and_how_much_never_the_text(make_app, access):
    app = make_app()
    c = TestClient(app)
    ask(c, access, ASK)
    rows = app.state.records.rows("claude_calls")
    assert rows[0]["actor"] == SAVER and rows[0]["model"] == "claude-sonnet-5-5"
    assert (rows[0]["input_tokens"], rows[0]["output_tokens"]) == (100, 50)
    assert "private paragraph" not in str(rows)


def test_a_provider_error_is_reported_without_its_details(client, access, engine):
    engine.fail = True
    r = ask(client, access, ASK)
    assert r.status_code == 502
    assert "secret request text" not in r.text


def test_claude_switched_off_says_so(make_app, access):
    c = TestClient(make_app(no_engine=True))
    r = ask(c, access, ASK)
    assert r.status_code == 503


def test_a_request_from_another_website_is_refused(client, access, engine):
    r = ask(client, access, ASK, Origin="https://evil.example")
    assert r.status_code == 403
    assert engine.calls == []
    assert ORIGIN != "https://evil.example"


def test_the_fallbacks_setting_is_dropped_not_passed_on(client, access, engine):
    r = ask(client, access, {**ASK, "fallbacks": "default"})
    assert r.status_code == 200
    assert "fallbacks" not in engine.calls[0][1]
