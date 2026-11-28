"""F22 — trivial auto-fix: whitespace-only fixes, off by default, and the
autofix_push Gate action that only an explicit config allowlist entry can
release (never the approval queue)."""
import pytest

from conftest import make_controller
from sentry.analysis import autofix
from sentry.analysis.diffparse import parse_diff
from sentry.errors import Denied
from sentry.safety.allowlist import classify


# ---------------------------------------------------------------------------
# detection + the pure fix transform
# ---------------------------------------------------------------------------
WS_DIFF = (
    "diff --git a/src/textkit.py b/src/textkit.py\n"
    "--- a/src/textkit.py\n"
    "+++ b/src/textkit.py\n"
    "@@ -1,2 +1,3 @@\n"
    " \"\"\"Tiny text utilities.\"\"\"\n"
    " import re\n"
    "+SHOUT_SUFFIX = \"!\"   \n"
    "\\ No newline at end of file\n"
)

CRLF_DIFF = (
    "diff --git a/notes.txt b/notes.txt\r\n"
    "--- a/notes.txt\r\n"
    "+++ b/notes.txt\r\n"
    "@@ -0,0 +1,2 @@\r\n"
    "+first line\r\n"
    "+second line\r\n"
)


def test_diffparse_records_no_final_newline():
    files = parse_diff(WS_DIFF)
    assert files[0].no_final_newline is True
    assert files[0].crlf is False


def test_diffparse_records_crlf():
    files = parse_diff(CRLF_DIFF)
    assert files[0].crlf is True
    # line texts are clean (no stray \r)
    assert all("\r" not in text for _, text in files[0].added)


def test_detect_trivial_counts():
    issues = autofix.detect_trivial(parse_diff(WS_DIFF))
    assert issues.trailing_ws_lines == 1
    assert issues.missing_final_newline == 1
    assert issues.total == 2
    assert issues.files == ["src/textkit.py"]
    issues2 = autofix.detect_trivial(parse_diff(CRLF_DIFF))
    assert issues2.crlf_files == 1


def test_detect_trivial_ignores_binaries_and_non_text():
    diff = ("diff --git a/logo.png b/logo.png\n"
            "Binary files a/logo.png and b/logo.png differ\n")
    assert autofix.detect_trivial(parse_diff(diff)).total == 0
    assert not autofix.is_text_file("logo.png")
    assert autofix.is_text_file("src/app.py")
    assert autofix.is_text_file("Makefile")


def test_fix_content():
    fixed, counts = autofix.fix_content("a = 1   \r\nb = 2\t\nlast")
    assert fixed == "a = 1\nb = 2\nlast\n"
    assert counts["crlf_lines"] == 1
    assert counts["trailing_ws_lines"] == 2
    assert counts["final_newline_added"] is True
    # already-clean content is untouched; empty stays empty
    assert autofix.fix_content("clean\n")[0] == "clean\n"
    assert autofix.fix_content("")[0] == ""


# ---------------------------------------------------------------------------
# the Gate: autofix_push is allowlist-only
# ---------------------------------------------------------------------------
def test_classify_autofix_push_denied_by_default():
    from sentry.config import DEFAULT_ALLOW, DEFAULT_DENY
    assert classify("autofix_push", DEFAULT_ALLOW, DEFAULT_DENY) == "deny"
    assert classify("autofix_push", ["comment", "label", "status"],
                    DEFAULT_DENY) == "deny"


def test_classify_autofix_push_allowlisted():
    from sentry.config import DEFAULT_DENY
    assert classify("autofix_push", ["comment", "autofix_push"],
                    DEFAULT_DENY) == "allow"
    # an explicit denylist entry still wins over the allowlist
    assert classify("autofix_push", ["autofix_push"],
                    ["autofix_push"]) == "deny"


def test_gate_denies_autofix_push_without_allowlist(tmp_path):
    ctl = make_controller(tmp_path)
    ctl.gate.bind("r_test", "ACT")
    with pytest.raises(Denied):
        ctl.gate.call("autofix_push", "github.autofix_push", lambda: "never")


# ---------------------------------------------------------------------------
# controller behaviour: disabled = note only; enabled needs both switches
# ---------------------------------------------------------------------------
class FakeGitHub:
    """Live-mode double whose head SHA follows the autofix push."""

    def __init__(self, head_sha: str):
        self._head_sha = head_sha
        self._labels = ["sentry:safe", "sentry:needs-human", "sentry:risky"]
        self._pr_labels: list[str] = []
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
        return {"id": 777}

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
        self.statuses.append({"sha": sha, "state": state})
        return {"id": 1}


def _ws_fixture() -> dict:
    return {
        "pr_number": 21,
        "title": "Tidy the shout helper",
        "body": "Small tidy-up of the textkit module.",
        "author": "teammate-dev",
        "base_sha": "basesha0000000000000000000000000000ws",
        "head_sha": "headsha00000000000000000000000000ws1",
        "head_ref": "tidy-branch",
        "write_head_sha": "headsha00000000000000000000000000ws1",
        "commits": [{"sha": "c1", "message": "style: tidy shout helper"}],
        "diff": WS_DIFF,
        "sandbox": {
            "test_command": "python3 -m pytest -q",
            "files": {
                "src/__init__.py": "",
                "src/textkit.py": "\"\"\"Tiny text utilities.\"\"\"\nimport re\n\n"
                                  "SHOUT_SUFFIX = \"!\"\n",
                "tests/__init__.py": "",
                "tests/test_textkit.py":
                    "from src.textkit import SHOUT_SUFFIX\n\n\n"
                    "def test_suffix():\n    assert SHOUT_SUFFIX == \"!\"\n",
            },
        },
    }


def test_disabled_autofix_is_note_only(tmp_path):
    ctl = make_controller(tmp_path)
    assert ctl.cfg.autofix_enabled is False  # committed default
    fake = FakeGitHub(_ws_fixture()["head_sha"])
    ctl.github = fake
    result = ctl.run_fixture(_ws_fixture(), force=True, dry_run=False)
    assert result["outcome"] == "DONE"
    assert result["got_back"]["trivial_fixes"]["count"] == 2
    tools = [c["tool"] for c in result["called"]]
    assert "github.autofix_push" not in tools
    assert fake.comments and "### Trivial fixes" in fake.comments[0]
    assert "did not apply them" in fake.comments[0]
    assert "2 trivial whitespace fix(es)" in fake.comments[0]


def test_enabled_but_not_allowlisted_stays_note_only(tmp_path, monkeypatch):
    ctl = make_controller(tmp_path)
    ctl.cfg.autofix_enabled = True           # switch 1 only — not enough
    calls = []
    monkeypatch.setattr("sentry.tools.gitfix.push_autofix",
                        lambda *a, **k: calls.append(a) or {})
    fake = FakeGitHub(_ws_fixture()["head_sha"])
    ctl.github = fake
    result = ctl.run_fixture(_ws_fixture(), force=True, dry_run=False)
    assert result["outcome"] == "DONE"
    assert calls == []                       # the push function never ran
    decided = {d["step"]: d["value"] for d in result["decided"]}
    assert decided.get("autofix") == "skipped — not allow-listed"
    assert "did not apply them" in fake.comments[0]


def test_enabled_and_allowlisted_pushes_fix(tmp_path, monkeypatch):
    ctl = make_controller(tmp_path)
    ctl.cfg.autofix_enabled = True           # switch 1
    ctl.cfg.allow = ["comment", "label", "status", "autofix_push"]  # switch 2
    fake = FakeGitHub(_ws_fixture()["head_sha"])
    new_sha = "fixsha0000000000000000000000000000f22"

    def fake_push(repo, branch, expected_head, paths, token):
        assert branch == "tidy-branch"
        assert expected_head == _ws_fixture()["head_sha"]
        fake._head_sha = new_sha             # the branch moved to the fix
        return {"commit": new_sha, "files": ["src/textkit.py"],
                "fixes": {"crlf_lines": 0, "trailing_ws_lines": 1,
                          "final_newline_added": 1}}

    monkeypatch.setattr("sentry.tools.gitfix.push_autofix", fake_push)
    ctl.github = fake
    result = ctl.run_fixture(_ws_fixture(), force=True, dry_run=False)
    assert result["outcome"] == "DONE"
    assert result["got_back"]["autofix"]["commit"] == new_sha
    assert result["head_sha"] == new_sha
    assert fake.comments and "Whitespace-only fixes were applied in commit" \
        in fake.comments[0]
    assert "No code was changed" in fake.comments[0]
    # the commit status binds to the NEW head, not the reviewed one
    assert fake.statuses and fake.statuses[0]["sha"] == new_sha
    # and the push is in the audit log as an allowed gated action
    audit = (tmp_path / "audit.jsonl").read_text()
    assert "github.autofix_push" in audit


def test_autofix_push_failure_continues_note_only(tmp_path, monkeypatch):
    ctl = make_controller(tmp_path)
    ctl.cfg.autofix_enabled = True
    ctl.cfg.allow = ["comment", "label", "status", "autofix_push"]

    def boom(*a, **k):
        raise RuntimeError("head moved: expected abc, branch is at def")

    monkeypatch.setattr("sentry.tools.gitfix.push_autofix", boom)
    fake = FakeGitHub(_ws_fixture()["head_sha"])
    ctl.github = fake
    result = ctl.run_fixture(_ws_fixture(), force=True, dry_run=False)
    assert result["outcome"] == "DONE"       # a failed fix never fails a run
    decided = {d["step"]: d["value"] for d in result["decided"]}
    assert decided.get("autofix") == "push failed — continuing note-only"
    assert "did not apply them" in fake.comments[0]
