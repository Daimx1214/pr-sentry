"""F21 — commit status on the head SHA, posted through the Gate.

Mapping: safe -> success, needs-human -> pending, risky -> failure,
context always "PR Sentry". The stale-SHA rule applies to this write
too: if the head moved after the comment/label landed, the status is
aborted and recorded, never posted to the wrong SHA.
"""
import pytest

from conftest import load_fixture, make_controller


class FakeGitHub:
    """Minimal live-mode GitHub double: records comments and statuses."""

    def __init__(self, head_sha: str, status_error: Exception | None = None):
        self._head_sha = head_sha
        self._labels = ["sentry:safe", "sentry:needs-human", "sentry:risky"]
        self._pr_labels: list[str] = []
        self._status_error = status_error
        self.statuses: list[dict] = []
        self.comments: list[str] = []

    def list_labels(self):
        return list(self._labels)

    def create_label(self, name, color, description=""):
        self._labels.append(name)

    def find_marker_comment(self, number, marker_prefix):
        return None

    def post_comment(self, number, body):
        self.comments.append(body)
        return {"id": 4242}

    def patch_comment(self, comment_id, body):
        return {"id": comment_id}

    def get_pr(self, number):
        return {"labels": [{"name": n} for n in self._pr_labels]}

    def remove_label(self, number, name):
        self._pr_labels.remove(name)

    def add_label(self, number, name):
        self._pr_labels.append(name)

    def get_head_sha(self, number):
        return self._head_sha

    def post_status(self, sha, state, context, description):
        if self._status_error is not None:
            raise self._status_error
        self.statuses.append({"sha": sha, "state": state, "context": context,
                              "description": description})
        return {"id": 1}


def _run_with_fake(tmp_path, fixture_name: str, fake_head: str | None = None,
                   status_error: Exception | None = None):
    ctl = make_controller(tmp_path)
    fixture = load_fixture(fixture_name)
    fixture["write_head_sha"] = fixture["head_sha"]  # main stale check passes
    fake = FakeGitHub(fake_head if fake_head is not None else fixture["head_sha"],
                      status_error=status_error)
    ctl.github = fake
    result = ctl.run_fixture(fixture, force=True, dry_run=False)
    return result, fake


@pytest.mark.parametrize("fixture_name,state,description", [
    ("pr_clean", "success", "PR Sentry: safe (not an approval)"),
    ("pr_auth_change", "pending", "PR Sentry: needs a human look"),
    ("pr_leaked_key", "failure", "PR Sentry: risky findings"),
])
def test_status_mapping(tmp_path, fixture_name, state, description):
    fixture = load_fixture(fixture_name)
    result, fake = _run_with_fake(tmp_path, fixture_name)
    assert result["outcome"] == "DONE"
    assert fake.statuses == [{"sha": fixture["head_sha"], "state": state,
                              "context": "PR Sentry", "description": description}]
    tools = [c["tool"] for c in result["called"]]
    assert "github.post_status" in tools
    assert result["commit_status"]["state"] == state


def test_status_aborted_when_head_moves_before_status_write(tmp_path):
    fixture = load_fixture("pr_clean")
    result, fake = _run_with_fake(tmp_path, "pr_clean", fake_head="a-newer-head-sha")
    assert result["outcome"] == "DONE"          # comment + label already landed
    assert fake.comments, "the review comment was still posted"
    assert fake.statuses == []                  # ...but no status on the wrong SHA
    status_calls = [c for c in result["called"] if c["tool"] == "github.post_status"]
    assert status_calls and status_calls[0]["status"] == "skipped"
    steps = [d["step"] for d in result["decided"]]
    assert "stale_sha" in steps


def test_status_not_posted_in_dry_run(tmp_path):
    ctl = make_controller(tmp_path)
    fixture = load_fixture("pr_clean")
    fake = FakeGitHub(fixture["head_sha"])
    ctl.github = fake
    result = ctl.run_fixture(fixture, force=True, dry_run=True)
    assert result["outcome"] == "DONE"
    assert fake.statuses == []
    status_calls = [c for c in result["called"] if c["tool"] == "github.post_status"]
    assert status_calls and status_calls[0]["status"] == "dry-run"


def test_status_failure_does_not_fail_the_run(tmp_path):
    result, fake = _run_with_fake(tmp_path, "pr_clean",
                                  status_error=RuntimeError("statuses API down"))
    assert result["outcome"] == "DONE"
    assert fake.statuses == []
    decided = {d["step"]: d["value"] for d in result["decided"]}
    assert decided.get("commit_status") == "post failed"
