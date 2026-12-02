import sys
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from src.errors import Problem
from src.services import cleanout


class Conn:
    def execute(self, statement, *args):
        return None

    def __init__(self, run, review, orders=None, impact=None, candidates=None):
        self.run = run
        self.review = review
        self.orders = orders or []
        self.impact = impact
        self.candidates = candidates or []
        self.inserted = []


def run_row(state="succeeded", report=None):
    return {"id": "run-1", "dataset_id": "ds-1", "state": state,
            "report": report if report is not None else {
                "dataset_sha256": "x" * 64,
                "handoff": {"metric": "holdout_p90_profile_distance", "threshold": 0.5,
                            "observed": 0.2, "eligible": True, "scenario_count": 2,
                            "scenarios": {"worst_scenario": "S01"}},
                "scenarios": [{"scenario": "S01", "offsets": {"G1": 0.0}}],
                "candidates": [{"id": "b1", "street_segment": "S", "chainage_m": 10.0,
                                "basin_profile": "P1", "reference_basin_id": "r1",
                                "worst_scenario": "S01", "profile_distance": 1.0,
                                "profile_distance_limit": 0.32, "water_30min_mm": 40.0,
                                "reference_water_30min_mm": 18.0, "block_reasons": "",
                                "scenarios": [{"scenario": "S01", "qualified": True}]}],
                "scenario_count": 2, "calibration_pins": {},
            }}


class FakeCleanout:
    def latest_impact(self, conn, run_id):
        return conn.impact

    def orders_for_run(self, conn, run_id):
        return conn.orders

    def insert_order(self, conn, run_id, record, basis, planned, actor_id):
        row = {"id": "order-1", "basin_id": record["id"], "street_segment": record["street_segment"],
               "chainage_m": record["chainage_m"], "basin_profile": "P1",
               "reference_basin_id": record["reference_basin_id"], "planned_quantity": planned,
               "settled_quantity": 0, "settleable_quantity": planned, "state": "ordered",
               "pause_reason": None, "basis": basis}
        conn.orders.append(row)
        conn.inserted.append(row)
        return row

    def insert_event(self, *args, **kwargs):
        pass

    def confirmations_for_order(self, conn, order_id):
        return []

    def __getattr__(self, name):
        raise AssertionError(f"unexpected model call {name}")


class FakeAudit:
    def record(self, *args, **kwargs):
        pass


class FakeRuns:
    def retrieve(self, conn, run_id, lock=False):
        return conn.run


class FakeReviews:
    def retrieve(self, conn, run_id):
        return conn.review


@pytest.fixture
def wired(monkeypatch):
    @contextmanager
    def connection():
        yield state.conn

    state = type("State", (), {})()
    state.conn = None
    monkeypatch.setattr(cleanout, "pool", type("P", (), {"connection": staticmethod(connection)}))
    monkeypatch.setattr(cleanout, "cleanout", FakeCleanout())
    monkeypatch.setattr(cleanout, "audit", FakeAudit())
    monkeypatch.setattr(cleanout, "runs", FakeRuns())
    monkeypatch.setattr(cleanout, "reviews", FakeReviews())
    return state


def test_orders_require_approval(wired):
    wired.conn = Conn(run_row(), None)
    with pytest.raises(Problem) as caught:
        cleanout.create_orders("run-1", "u1")
    assert caught.value.status == 409
    assert caught.value.code == "cleanout_not_approved"


def test_rejected_run_cannot_open_orders(wired):
    wired.conn = Conn(run_row(), {"verdict": "reject"})
    with pytest.raises(Problem) as caught:
        cleanout.create_orders("run-1", "u1")
    assert caught.value.code == "cleanout_not_approved"


def test_failed_gate_cannot_open_orders(wired):
    report = run_row()["report"]
    report["handoff"] = {**report["handoff"], "eligible": False, "observed": 0.9}
    wired.conn = Conn(run_row(report=report), {"verdict": "approve"})
    with pytest.raises(Problem) as caught:
        cleanout.create_orders("run-1", "u1")
    assert caught.value.code == "gate_not_met"


def test_calibration_pause_blocks_order_opening(wired):
    wired.conn = Conn(run_row(), {"verdict": "approve"},
                      impact={"outcome": "paused"})
    with pytest.raises(Problem) as caught:
        cleanout.create_orders("run-1", "u1")
    assert caught.value.code == "run_paused_by_calibration"


def test_approved_run_opens_one_order_per_qualified_pool_with_basis(wired):
    wired.conn = Conn(run_row(), {"verdict": "approve", "reviewer": "rev1",
                                  "created_at": __import__("datetime").datetime(2026, 1, 1)})
    result = cleanout.create_orders("run-1", "u1")
    assert result["order_count"] == 1
    assert result["settleable_total"] == 1
    order = result["orders"][0]
    assert order["basis"]["review"]["verdict"] == "approve"
    assert order["basis"]["qualification"]["profile_distance"] == 1.0
    assert order["basis"]["scenario_offsets"] == {"S01": {"G1": 0.0}}


def test_idempotent_reopen_returns_existing_orders(wired):
    existing = [{"id": "order-1", "basin_id": "b1", "street_segment": "S", "chainage_m": 10.0,
                 "basin_profile": "P1", "reference_basin_id": "r1", "planned_quantity": 1,
                 "settled_quantity": 0, "settleable_quantity": 1, "state": "ordered",
                 "pause_reason": None, "basis": {}}]
    wired.conn = Conn(run_row(), {"verdict": "approve"}, orders=existing)
    result = cleanout.create_orders("run-1", "u1")
    assert result["order_count"] == 1
    assert wired.conn.inserted == []
