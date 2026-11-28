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


def test_kill_switch_wins_over_allowlist(tmp_path):
    ctl = make_controller(tmp_path)
    ctl.gate.bind("r_test", "ACT")
    ctl.kill.stop_file.write_text("halt\n")
    from sentry.errors import Halted
    with pytest.raises(Halted):
        ctl.gate.call("comment", "github.post_comment", lambda: "never")
