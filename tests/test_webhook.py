"""F4 — Webhook receiver on the dashboard app.

HMAC-SHA256 signature verification (X-Hub-Signature-256) against
WEBHOOK_SECRET; disabled (503) when the secret is unset; only
pull_request opened/synchronize/reopened events for the configured
repo queue a review, answered 202 immediately.
"""
import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from sentry.dashboard import server

SECRET = "test-webhook-secret"
REPO = "owner/sandbox"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server.CFG, "repo", REPO)
    monkeypatch.setattr(server.CFG, "audit_file", tmp_path / "audit.jsonl")
    calls: list[int] = []
    monkeypatch.setattr(server, "_review_pr", lambda n: calls.append(n))
    with TestClient(server.app) as c:
        yield c, calls


def _sign(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _post(client, payload: dict, event: str = "pull_request",
          secret: str | None = SECRET, signature: str | None = "valid"):
    body = json.dumps(payload).encode()
    headers = {"X-GitHub-Event": event, "Content-Type": "application/json"}
    if signature == "valid":
        headers["X-Hub-Signature-256"] = _sign(body, secret or SECRET)
    elif signature is not None:
        headers["X-Hub-Signature-256"] = signature
    return client.post("/webhook", content=body, headers=headers)


def _pr_payload(action: str = "opened", repo: str = REPO, number: int = 7) -> dict:
    return {"action": action, "repository": {"full_name": repo},
            "pull_request": {"number": number}}


def test_disabled_without_secret(client, monkeypatch):
    c, calls = client
    monkeypatch.delenv("WEBHOOK_SECRET", raising=False)
    resp = _post(c, _pr_payload())
    assert resp.status_code == 503
    assert calls == []


def test_bad_signature_rejected(client, monkeypatch):
    c, calls = client
    monkeypatch.setenv("WEBHOOK_SECRET", SECRET)
    resp = _post(c, _pr_payload(), signature="sha256=" + "0" * 64)
    assert resp.status_code == 401
    assert calls == []


def test_missing_signature_rejected(client, monkeypatch):
    c, calls = client
    monkeypatch.setenv("WEBHOOK_SECRET", SECRET)
    resp = _post(c, _pr_payload(), signature=None)
    assert resp.status_code == 401
    assert calls == []


def test_wrong_secret_rejected(client, monkeypatch):
    c, calls = client
    monkeypatch.setenv("WEBHOOK_SECRET", SECRET)
    resp = _post(c, _pr_payload(), secret="some-other-secret")
    assert resp.status_code == 401
    assert calls == []


def test_ping_event_ok(client, monkeypatch):
    c, calls = client
    monkeypatch.setenv("WEBHOOK_SECRET", SECRET)
    resp = _post(c, {"zen": "hi"}, event="ping")
    assert resp.status_code == 200
    assert calls == []


def test_non_pr_event_ignored(client, monkeypatch):
    c, calls = client
    monkeypatch.setenv("WEBHOOK_SECRET", SECRET)
    resp = _post(c, {"ref": "refs/heads/main"}, event="push")
    assert resp.status_code == 200
    assert calls == []


@pytest.mark.parametrize("action", ["opened", "synchronize", "reopened"])
def test_reviewable_actions_queue_a_review(client, monkeypatch, action):
    c, calls = client
    monkeypatch.setenv("WEBHOOK_SECRET", SECRET)
    resp = _post(c, _pr_payload(action=action, number=12))
    assert resp.status_code == 202
    assert calls == [12]


def test_closed_action_ignored(client, monkeypatch):
    c, calls = client
    monkeypatch.setenv("WEBHOOK_SECRET", SECRET)
    resp = _post(c, _pr_payload(action="closed"))
    assert resp.status_code == 200
    assert calls == []


def test_other_repo_ignored(client, monkeypatch):
    c, calls = client
    monkeypatch.setenv("WEBHOOK_SECRET", SECRET)
    resp = _post(c, _pr_payload(repo="someone/else"))
    assert resp.status_code == 200
    assert calls == []
