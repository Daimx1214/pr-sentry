"""F3 — idempotency: same (repo, PR, SHA) is never reviewed twice."""
from conftest import load_fixture, make_controller


def test_second_run_same_sha_is_noop(tmp_path):
    ctl = make_controller(tmp_path)
    fixture = load_fixture("pr_clean")
    first = ctl.run_fixture(fixture, force=False)
    assert first["outcome"] == "DONE"
    second = ctl.run_fixture(fixture, force=False)
    assert second["outcome"] == "SKIPPED"


def test_new_sha_triggers_fresh_review(tmp_path):
    ctl = make_controller(tmp_path)
    fixture = load_fixture("pr_clean")
    assert ctl.run_fixture(fixture, force=False)["outcome"] == "DONE"
    fixture2 = dict(fixture)
    fixture2["head_sha"] = "a-brand-new-head-sha"
    assert ctl.run_fixture(fixture2, force=False)["outcome"] == "DONE"


def test_force_reruns_same_sha(tmp_path):
    ctl = make_controller(tmp_path)
    fixture = load_fixture("pr_clean")
    assert ctl.run_fixture(fixture, force=True)["outcome"] == "DONE"
    assert ctl.run_fixture(fixture, force=True)["outcome"] == "DONE"
