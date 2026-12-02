"""Clean-out order state transitions kept free of storage concerns."""

OPEN_STATES = ("ordered", "resumed")


def settleable(planned, settled, state):
    """Work still open to report and settle. A paused order holds nothing until requalified."""
    if state not in OPEN_STATES:
        return 0.0
    return max(0.0, round(float(planned) - float(settled), 6))


def apply_confirmation(planned, settled, extra, state):
    """Return the next state after accepting a work report, or raise on over-reporting."""
    if state not in OPEN_STATES:
        raise ValueError("Only an open clean-out order accepts a work report.")
    total = round(float(settled) + float(extra), 6)
    if total > float(planned) + 1e-9:
        raise ValueError("Reported work exceeds the order's outstanding quantity.")
    state = "settled" if abs(total - float(planned)) <= 1e-9 else "ordered"
    return state, total, settleable(planned, total, state)
