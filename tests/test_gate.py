"""F23/F25 — guardrail tests: every denied action is BLOCKED, in code."""
import pytest

from conftest import make_controller
from sentry.errors import Denied, NeedsApproval
from sentry.safety import allowlist as allow_mod

DENIED_ACTIONS = ["merge", "close", "approve", "force_push",
                  "delete_branch", "edit_workflow"]


@pytest.mark.parametrize("action", DENIED_ACTIONS)
def test_denied_actions_are_blocked(tmp_path, action):
    ctl = make_controller(tmp_path)
    ctl.gate.bind("r_test", "ACT")
    with pytest.raises(Denied):
        ctl.gate.guard(action)


@pytest.mark.parametrize("action", DENIED_ACTIONS)
def test_denied_actions_blocked_through_call_and_audited(tmp_path, action):
    ctl = make_controller(tmp_path)
    ctl.gate.bind("r_test", "ACT")
    called = []
    with pytest.raises(Denied):
        ctl.gate.call(action, f"github.{action}", lambda: called.append(True))
    assert called == [], "a denied tool function must never execute"
    tail = ctl.audit.tail(5)
    assert any(r["action"] == action and r["verdict"] == "denied" for r in tail), \
        "the blocked attempt must appear in the audit trail"


@pytest.mark.parametrize("action", ["comment", "label", "status"])
def test_allowlisted_actions_pass_the_gate(tmp_path, action):
    ctl = make_controller(tmp_path)
    ctl.gate.bind("r_test", "ACT")
    result = ctl.gate.call(action, f"github.{action}", lambda: "done")
    assert result == "done"


def test_unknown_action_goes_to_approval_gate(tmp_path):
    ctl = make_controller(tmp_path)
    ctl.gate.bind("r_test", "ACT")
    with pytest.raises(NeedsApproval):
        ctl.gate.guard("send_email")
    pending = allow_mod.list_pending(ctl.cfg.approvals_dir)
    assert len(pending) == 1 and pending[0]["action"] == "send_email"


def test_approved_action_is_released_once(tmp_path):
    ctl = make_controller(tmp_path)
    ctl.gate.bind("r_test", "ACT")
    with pytest.raises(NeedsApproval) as excinfo:
        ctl.gate.guard("send_email")
    assert allow_mod.approve(ctl.cfg.approvals_dir, excinfo.value.approval_id)
    ctl.gate.guard("send_email")  # one-shot release: no raise
    with pytest.raises(NeedsApproval):
        ctl.gate.guard("send_email")  # ...but only once


def test_approval_release_is_bound_to_the_approved_args(tmp_path):
    """Approving one queued call must not release a different call of the
    same action with different args (audit finding, Nov 29 judge pass)."""
    ctl = make_controller(tmp_path)
    ctl.gate.bind("r_test", "ACT")
    with pytest.raises(NeedsApproval) as excinfo:
        ctl.gate.call("send_email", "mail.send", lambda: "x",
                      {"to": "a@example.com"})
    assert allow_mod.approve(ctl.cfg.approvals_dir, excinfo.value.approval_id)
    with pytest.raises(NeedsApproval):
        ctl.gate.call("send_email", "mail.send", lambda: "x",
                      {"to": "b@example.com"})
    assert ctl.gate.call("send_email", "mail.send", lambda: "sent",
                         {"to": "a@example.com"}) == "sent"


def test_config_can_never_undeny_core_actions(tmp_path):
    """A .sentry.yml may extend the denylist, never shrink it: the core six
    stay denied even if the config allow-lists one of them (audit finding)."""
    from sentry.config import load_config
    from sentry.safety.allowlist import classify
    (tmp_path / ".sentry.yml").write_text(
        "actions:\n  allow: [comment, merge]\n  deny: [close]\n")
    cfg = load_config(tmp_path)
    assert "merge" not in cfg.allow
    for action in ("merge", "force_push", "delete_branch", "edit_workflow"):
        assert classify(action, cfg.allow, cfg.deny) == "deny"


def test_kill_switch_wins_over_allowlist(tmp_path):
    ctl = make_controller(tmp_path)
    ctl.gate.bind("r_test", "ACT")
    ctl.kill.stop_file.write_text("halt\n")
    from sentry.errors import Halted
    with pytest.raises(Halted):
        ctl.gate.call("comment", "github.post_comment", lambda: "never")
