import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from src.domain import order_state


def test_paused_order_settles_nothing_more():
    assert order_state.settleable(1, 0, "ordered") == 1
    assert order_state.settleable(1, 0, "resumed") == 1
    assert order_state.settleable(1, 0, "paused") == 0
    assert order_state.settleable(1, 1, "settled") == 0


def test_confirmation_order_is_additive_and_settles_at_planned():
    state, settled, settleable = order_state.apply_confirmation(3, 0, 1, "ordered")
    assert (state, settled, settleable) == ("ordered", 1, 2)
    state, settled, settleable = order_state.apply_confirmation(3, 1, 2, "resumed")
    assert (state, settled, settleable) == ("settled", 3, 0)


def test_over_reporting_is_rejected():
    with pytest.raises(ValueError):
        order_state.apply_confirmation(1, 0, 2, "ordered")


def test_paused_order_rejects_new_work():
    with pytest.raises(ValueError):
        order_state.apply_confirmation(1, 0, 1, "paused")
