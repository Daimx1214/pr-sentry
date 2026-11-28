"""Stale-SHA rule: if the head moved mid-run, the write is aborted."""
from conftest import load_fixture, make_controller


def test_stale_sha_aborts_write(tmp_path):
    ctl = make_controller(tmp_path)
    fixture = load_fixture("pr_clean")
    fixture["write_head_sha"] = "someone-pushed-a-new-head"
    result = ctl.run_fixture(fixture, force=True, dry_run=False)
    assert result["outcome"] == "FAILED_SAFE"
    steps = [d["step"] for d in result["decided"]]
    assert "stale_sha" in steps
    tools = [c["tool"] for c in result["called"]]
    assert "github.post_comment" not in tools
    assert "github.patch_comment" not in tools


def test_matching_sha_proceeds_past_the_check(tmp_path):
    ctl = make_controller(tmp_path)
    fixture = load_fixture("pr_clean")
    fixture["write_head_sha"] = fixture["head_sha"]
    # dry-run: reaches DONE without needing a GitHub client
    result = ctl.run_fixture(fixture, force=True, dry_run=True)
    assert result["outcome"] == "DONE"
