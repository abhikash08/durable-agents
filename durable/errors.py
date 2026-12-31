class LeaseLost(Exception):
    """Another worker owns the run, so this worker must stop writing to it."""


class NonDeterminismError(Exception):
    """Replay requested a different step from the one in the log."""


class StepFailed(Exception):
    """A step finished with an error that has been recorded."""


class TransientError(Exception):
    """Raise from a tool when the same call may succeed if retried."""


class UncertainOutcome(Exception):
    """A non-idempotent call may or may not have taken effect."""
