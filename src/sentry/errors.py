"""Shared exception types for PR Sentry."""


class SentryError(Exception):
    """Base class for all PR Sentry errors."""


class Halted(SentryError):
    """The kill switch fired. The run must stop immediately and save a partial trace."""

    def __init__(self, source: str):
        super().__init__(f"kill switch triggered via {source}")
        self.source = source


class Denied(SentryError):
    """An action on the denylist was attempted. Blocked by the gate, always."""

    def __init__(self, action: str):
        super().__init__(f"action '{action}' is on the denylist and was blocked")
        self.action = action


class NeedsApproval(SentryError):
    """An action outside the allowlist was requested; it has been queued for a human."""

    def __init__(self, approval_id: str, action: str):
        super().__init__(f"action '{action}' queued for approval as {approval_id}")
        self.approval_id = approval_id
        self.action = action


class BudgetExceeded(SentryError):
    """A configured budget/rate limit was breached. The agent halts and records why."""

    def __init__(self, what: str):
        super().__init__(f"budget exceeded: {what}")
        self.what = what


class StaleSha(SentryError):
    """The PR head SHA changed mid-run. Writes are aborted; the run restarts fresh."""

    def __init__(self, expected: str, actual: str):
        super().__init__(f"head SHA changed mid-run: expected {expected}, found {actual}")
        self.expected = expected
        self.actual = actual


class FetchFailed(SentryError):
    """A context fetch failed after retries. The run ends FAILED_SAFE."""
