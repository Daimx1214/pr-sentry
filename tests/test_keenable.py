"""F15 — Keenable dependency-advisory lookup: bounded, optional, and it
never blocks a run. No key -> graceful skip recorded in the trace; HTTP
errors are swallowed and recorded; at most 3 lookups per run.
"""
from conftest import make_controller
from sentry.tools import search as search_mod

R5_FINDINGS = [
    {"rule": "R5", "severity": "High", "file": "requirements.txt", "line": 2,
     "note": "new dependency: requests 2.31.0", "evidence": "requests==2.31.0"},
    {"rule": "R5", "severity": "High", "file": "requirements.txt", "line": 3,
     "note": "major version bump: flask 2.0 -> 3.0", "evidence": "flask==3.0.0"},
    {"rule": "R5", "severity": "Medium", "file": "package.json", "line": 5,
     "note": "dependency added/changed in package.json: lodash 4.17.21",
     "evidence": "\"lodash\": \"^4.17.21\""},
    {"rule": "R5", "severity": "Medium", "file": "requirements.txt", "line": 4,
     "note": "dependency version change: requests 2.28 -> 2.31",
     "evidence": "requests==2.31.0"},
    {"rule": "R5", "severity": "High", "file": "pyproject.toml", "line": 9,
     "note": "new dependency: pydantic 2.5.0", "evidence": "pydantic==2.5.0"},
    {"rule": "R1", "severity": "Critical", "file": "x.py", "line": 1,
     "note": "possible secret", "evidence": ""},
]


class FakeResp:
    status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return {"results": [{"title": "CVE-2026-0001 in pkg",
                             "url": "https://example.test/adv/1"}]}


def test_package_extraction_dedupes_and_caps():
    pkgs = search_mod.packages_from_findings(R5_FINDINGS)
    assert pkgs == ["requests", "flask", "lodash"]  # pydantic cut by the cap of 3


def test_no_key_skips_gracefully(monkeypatch):
    monkeypatch.delenv("KEENABLE_API_KEY", raising=False)
    out = search_mod.collect_advisories(R5_FINDINGS)
    assert out["status"] == "keenable: skipped (no API key)"
    assert out["notes"] == []
    assert out["packages"] == ["requests", "flask", "lodash"]
    assert search_mod.lookup_advisories(["requests"]) == []


def test_no_dependency_findings_no_lookup(monkeypatch):
    monkeypatch.setenv("KEENABLE_API_KEY", "test-key")
    out = search_mod.collect_advisories(
        [{"rule": "R9", "severity": "Medium", "file": "a.py", "line": 1,
          "note": "dangerous pattern: eval() call", "evidence": ""}])
    assert out["notes"] == [] and out["packages"] == []


def test_bounded_lookups_and_notes(monkeypatch):
    monkeypatch.setenv("KEENABLE_API_KEY", "test-key")
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append(json["query"])
        return FakeResp()

    monkeypatch.setattr(search_mod.httpx, "post", fake_post)
    out = search_mod.collect_advisories(R5_FINDINGS)
    assert len(calls) == 3, "at most 3 Keenable lookups per run"
    assert out["status"].startswith("keenable: ok")
    assert len(out["notes"]) == 3
    assert out["notes"][0]["package"] == "requests"


def test_http_error_is_swallowed_and_recorded(monkeypatch):
    monkeypatch.setenv("KEENABLE_API_KEY", "test-key")

    def boom(url, headers=None, json=None, timeout=None):
        raise RuntimeError("connection reset")

    monkeypatch.setattr(search_mod.httpx, "post", boom)
    out = search_mod.collect_advisories(R5_FINDINGS)  # must not raise
    assert out["status"].startswith("keenable: error")
    assert out["notes"] == []


DEP_FIXTURE = {
    "repo": "local/fixtures",
    "pr_number": 99,
    "title": "Add requests dependency",
    "body": "",
    "author": "fixture",
    "head_sha": "depsha00000000000000000000000000000099",
    "diff": (
        "diff --git a/requirements.txt b/requirements.txt\n"
        "--- a/requirements.txt\n"
        "+++ b/requirements.txt\n"
        "@@ -1,1 +1,2 @@\n"
        " flask==3.0.0\n"
        "+requests==2.31.0\n"
    ),
}


def test_controller_records_skip_in_trace(tmp_path, monkeypatch):
    monkeypatch.delenv("KEENABLE_API_KEY", raising=False)
    # load_config() re-reads the repo .env via setdefault, which would
    # resurrect a real developer key; keep this test hermetic.
    monkeypatch.setattr("sentry.config.load_dotenv", lambda path: None)
    ctl = make_controller(tmp_path)
    result = ctl.run_fixture(DEP_FIXTURE, force=True)
    assert result["outcome"] == "DONE"
    assert result["got_back"]["keenable"] == "keenable: skipped (no API key)"
    tools = [c["tool"] for c in result["called"]]
    assert "search.keenable_advisories" in tools
