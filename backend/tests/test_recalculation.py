import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.services import calibration


class FakeConn:
    def __init__(self):
        self.state_updates = []
        self.basis_updates = []
        self.events = []


class FakeModel:
    def __init__(self, orders):
        self.orders = orders

    def lock_open_orders(self, conn, run_id):
        return list(self.orders)

    def set_order_state(self, conn, order_id, state, settleable, reason=None, correction_id=None):
        self.orders = [dict(order, state=state, settleable_quantity=settleable,
                            pause_reason=reason) if order["id"] == order_id else order
                        for order in self.orders]

    def insert_event(self, conn, run_id, order_id, action, state, detail, actor_id):
        conn.events.append((order_id, action, state))

    def update_basis(self, conn, order_id, basis):
        conn.basis_updates.append((order_id, basis))


def order(id, basin_id, planned=1, settled=0, state="ordered"):
    return {"id": id, "basin_id": basin_id, "run_id": "run-1", "planned_quantity": planned,
            "settled_quantity": settled, "state": state}


def report(candidates, eligible=True, metric=0.2):
    return {
        "handoff": {"metric": "holdout_p90_profile_distance", "threshold": 0.5,
                    "observed": metric, "eligible": eligible, "scenario_count": 2,
                    "scenarios": {"worst_scenario": "S01"}},
        "dataset_sha256": "x" * 64, "candidates": candidates,
        "calibration_pins": {"G1": 5.0}, "scenarios": [{"scenario": "S01", "offsets": {"G1": 5.0}}],
    }


def candidate(basin_id):
    return {"id": basin_id, "qualifies_all_scenarios": True, "worst_scenario": "S01",
            "profile_distance": 1.0,
            "profile_distance_limit": 0.32, "water_30min_mm": 40.0,
            "reference_basin_id": "ref", "reference_water_30min_mm": 18.0,
            "block_reasons": "", "scenarios": [{"scenario": "S01", "qualified": True}]}


def drive(monkeypatch, orders, recal_report, failure=None):
    fake = FakeModel(orders)
    for name in ("lock_open_orders", "set_order_state", "insert_event", "update_basis"):
        monkeypatch.setattr(calibration.cleanout, name, getattr(fake, name))
    conn = FakeConn()
    outcome, detail = calibration._apply_recalculation(
        conn, {"id": "run-1", "dataset_id": "ds-1"}, recal_report, failure,
        {"G1": 5.0}, {}, "corr-1")
    return outcome, detail, fake, conn


def test_calibration_pauses_every_open_order_when_gate_fails(monkeypatch):
    outcome, detail, fake, conn = drive(monkeypatch, [order("o1", "b1"), order("o2", "b2")],
                                        report([], eligible=False))
    assert outcome == "paused"
    assert all(item["state"] == "paused" for item in fake.orders)
    assert all(item["settleable_quantity"] == 0 for item in fake.orders)


def test_work_settled_before_pause_is_kept(monkeypatch):
    # 0.5 of 1 already confirmed; the pause freezes it and settles nothing further.
    outcome, detail, fake, conn = drive(monkeypatch, [order("o1", "b1", settled=0.5)], report([], eligible=False))
    assert fake.orders[0]["settled_quantity"] == 0.5
    assert fake.orders[0]["settleable_quantity"] == 0


def test_pool_that_stops_qualifying_keeps_run_paused_even_as_others_resume(monkeypatch):
    orders = [order("o1", "b1", state="paused"), order("o2", "b2")]
    outcome, detail, fake, conn = drive(monkeypatch, orders, report([candidate("b2")]))
    # b2 requalified, but b1 no longer qualifies, so the rain event stays paused overall.
    assert outcome == "paused"
    assert detail["resumed_orders"] == 0
    assert detail["orders_still_paused"] == 1
    states = {item["id"]: item["state"] for item in fake.orders}
    assert states["o1"] == "paused"
    assert states["o2"] == "ordered"


def test_requalified_paused_order_resumes_with_remaining_settleable(monkeypatch):
    orders = [order("o1", "b1", planned=1, settled=0.5, state="paused")]
    outcome, detail, fake, conn = drive(monkeypatch, orders, report([candidate("b1")]))
    assert outcome == "resumed"
    assert detail["orders_still_paused"] == 0
    assert fake.orders[0]["state"] == "resumed"
    assert fake.orders[0]["settleable_quantity"] == 0.5


def test_recalculation_failure_pauses_and_reports_reason(monkeypatch):
    outcome, detail, fake, conn = drive(monkeypatch, [order("o1", "b1")], None,
                                        failure="Water depth increased during an observation.")
    assert outcome == "paused"
    assert "increased" in detail
