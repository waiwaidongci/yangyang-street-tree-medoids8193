import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from src.domain import order_state


def test_two_reports_settle_in_confirmation_order():
    # Sequential confirmations with a shared clock: first 0.4, then 0.6 fills the stop.
    planned, settled = 1.0, 0.0
    state, settled, settleable = order_state.apply_confirmation(planned, settled, 0.4, "ordered")
    assert state == "ordered" and settled == 0.4 and settleable == 0.6
    state, settled, settleable = order_state.apply_confirmation(planned, settled, 0.6, "ordered")
    assert state == "settled" and settled == 1.0 and settleable == 0.0
    # Once settled, no further reporting is accepted.
    with pytest.raises(ValueError):
        order_state.apply_confirmation(planned, settled, 0.1, "settled")


def test_freeze_keeps_already_confirmed_quantity():
    # Work confirmed before a calibration pause stays in the order ledger (settled 0.4),
    # but nothing further becomes settleable while paused.
    assert order_state.settleable(1, 0.4, "paused") == 0
    assert order_state.settleable(1, 0.4, "ordered") == 0.6
