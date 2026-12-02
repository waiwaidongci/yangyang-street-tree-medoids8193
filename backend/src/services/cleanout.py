"""Clean-out orders: approval-gated creation, calibration pauses, work settlement.

Design notes tied to the handover rules:

* An order covers one pool of one approved rain run. It is created only when the run is
  approved, its worst-scenario handoff gate is met, and every gauge-offset scenario puts
  the pool beyond its representative's distance limit with more residual water than that
  representative. The order keeps the whole basis so read-back can reproduce the decision.
* A late calibration correction enters as ``pending``. Only once confirmed does it pin a
  gauge, pause the open orders of the rain event, and trigger a recomputation. An order
  resumes only when the recomputed run still qualifies under the newest calibration.
* Work reports and corrections both take an ``action_seq`` from one shared sequence at
  confirmation time, so two concurrent confirmations settle in confirmed order. Work
  confirmed before a pause stays settled; work cannot be reported again while paused.
"""
from src.database import pool
from src.domain import order_state
from src.enums import OrderState, RunState, Verdict
from src.errors import Problem
from src.models import audit, cleanout, reviews, runs


def _require_approved(conn, run_id, lock=False):
    run = runs.retrieve(conn, run_id, lock=lock)
    if run is None:
        raise Problem(404, "run_missing", "Run was not found.")
    decision = reviews.retrieve(conn, run_id)
    if decision is None or decision["verdict"] != Verdict.APPROVE:
        raise Problem(409, "cleanout_not_approved",
                      "A clean-out can open only after reviewer approval for this run.")
    if run["state"] != RunState.SUCCEEDED or not run["report"]:
        raise Problem(409, "run_not_complete", "Clean-out planning requires a successful run.")
    return run, decision


def _basis(run, record, review):
    handoff = run["report"]["handoff"]
    return {
        "run_id": str(run["id"]),
        "dataset_id": str(run["dataset_id"]),
        "dataset_sha256": run["report"]["dataset_sha256"],
        "review": {"verdict": review["verdict"], "reviewer": review["reviewer"],
                   "reviewed_at": review["created_at"].isoformat()},
        "gate": {"metric": handoff["metric"], "threshold": handoff["threshold"],
                 "observed": handoff["observed"], "eligible": handoff["eligible"],
                 "scenario_count": handoff.get("scenario_count"),
                 "scenarios": handoff.get("scenarios")},
        "calibration_pins": run["report"].get("calibration_pins", {}),
        "scenario_offsets": {item["scenario"]: item["offsets"] for item in run["report"]["scenarios"]},
        "qualification": {
            "worst_scenario": record["worst_scenario"],
            "profile_distance": record["profile_distance"],
            "profile_distance_limit": record["profile_distance_limit"],
            "water_30min_mm": record["water_30min_mm"],
            "reference_basin_id": record["reference_basin_id"],
            "reference_water_30min_mm": record["reference_water_30min_mm"],
            "block_reasons": record["block_reasons"],
            "scenarios": record["scenarios"],
        },
    }


def create_orders(run_id, actor_id):
    with pool.connection() as conn:
        # Serialize with calibration confirmation so a correction cannot interleave between
        # the approval check and the order inserts.
        conn.execute("SELECT pg_advisory_xact_lock(82831)")
        run, decision = _require_approved(conn, run_id, lock=True)
        impact = cleanout.latest_impact(conn, run_id)
        if impact is not None and impact["outcome"] == "paused":
            raise Problem(409, "run_paused_by_calibration",
                          "A confirmed calibration correction paused order opening for this rain event; "
                          "wait for the recomputation to requalify the run.")
        handoff = run["report"]["handoff"]
        if not handoff.get("eligible"):
            raise Problem(409, "gate_not_met", "The worst gauge-offset scenario did not meet the handoff rule.")
        # Re-opening an already-planned run returns the existing orders unchanged.
        existing = cleanout.orders_for_run(conn, run_id)
        if existing:
            return _readback(conn, run_id, existing)
        candidates = run["report"].get("candidates", [])
        if not candidates:
            raise Problem(422, "no_cleanout_candidates",
                          "No pool qualifies under every gauge-offset scenario for this run.")
        for record in candidates:
            basis = _basis(run, record, decision)
            row = cleanout.insert_order(conn, run_id, record, basis, 1, actor_id)
            cleanout.insert_event(conn, run_id, row["id"], "order.opened", row["state"],
                                  {"basin_id": record["id"], "scenarios": run["report"]["scenario_count"]},
                                  actor_id)
        audit.record(conn, actor_id, "cleanout.opened", run_id,
                     {"orders": len(candidates), "scenarios": run["report"]["scenario_count"]})
        return _readback(conn, run_id, cleanout.orders_for_run(conn, run_id))


def _readback(conn, run_id, orders):
    latest = cleanout.latest_impact(conn, run_id)
    items = []
    for order in orders:
        confirmations = cleanout.confirmations_for_order(conn, order["id"])
        items.append({
            "id": order["id"], "basin_id": order["basin_id"],
            "street_segment": order["street_segment"], "chainage_m": float(order["chainage_m"]),
            "basin_profile": order["basin_profile"], "reference_basin_id": order["reference_basin_id"],
            "state": order["state"],
            "planned_quantity": float(order["planned_quantity"]),
            "settled_quantity": float(order["settled_quantity"]),
            "settleable_quantity": float(order["settleable_quantity"]),
            "pause_reason": order["pause_reason"],
            "basis": order["basis"],
            "confirmations": [
                {"id": c["id"], "quantity": float(c["quantity"]), "note": c["note"],
                 "action_seq": c["action_seq"], "confirmed_at": c["confirmed_at"]}
                for c in confirmations
            ],
            "computed_settleable_quantity": order_state.settleable(
                order["planned_quantity"], order["settled_quantity"], order["state"]),
        })
    return {
        "run_id": run_id,
        "orders": items,
        "order_count": len(items),
        "settleable_total": round(sum(item["computed_settleable_quantity"] for item in items), 6),
        "last_calibration": None if latest is None else {
            "correction_id": latest["correction_id"], "outcome": latest["outcome"],
            "gate_eligible": latest["gate_eligible"], "action_seq": latest["action_seq"],
            "detail": latest["detail"],
        },
    }


def read(run_id):
    with pool.connection() as conn:
        run = runs.retrieve(conn, run_id)
        if run is None:
            raise Problem(404, "run_missing", "Run was not found.")
        orders = cleanout.orders_for_run(conn, run_id)
        if not orders:
            raise Problem(404, "orders_missing", "No clean-out orders have been opened for this run.")
        return _readback(conn, run_id, orders)


def read_order(order_id):
    with pool.connection() as conn:
        order = cleanout.retrieve_order(conn, order_id)
        if order is None:
            raise Problem(404, "order_missing", "Clean-out order was not found.")
        confirmations = cleanout.confirmations_for_order(conn, order_id)
        events = cleanout.events_for_order(conn, order_id)
    return {
        "id": order["id"], "run_id": order["run_id"], "basin_id": order["basin_id"],
        "street_segment": order["street_segment"], "chainage_m": float(order["chainage_m"]),
        "basin_profile": order["basin_profile"], "reference_basin_id": order["reference_basin_id"],
        "state": order["state"], "planned_quantity": float(order["planned_quantity"]),
        "settled_quantity": float(order["settled_quantity"]),
        "settleable_quantity": float(order["settleable_quantity"]),
        "computed_settleable_quantity": order_state.settleable(
            order["planned_quantity"], order["settled_quantity"], order["state"]),
        "pause_reason": order["pause_reason"], "basis": order["basis"],
        "confirmations": [
            {"id": c["id"], "quantity": float(c["quantity"]), "note": c["note"],
             "action_seq": c["action_seq"], "confirmed_at": c["confirmed_at"]}
            for c in confirmations
        ],
        "history": [
            {"action": e["action"], "state": e["state"], "detail": e["detail"],
             "created_at": e["created_at"]}
            for e in events
        ],
    }


def confirm_work(order_id, data, actor_id):
    """Report finished clean-out work. The shared action sequence fixes settlement order."""
    with pool.connection() as conn:
        # Same clock as calibration confirmation: concurrent reports and corrections settle in order.
        conn.execute("SELECT pg_advisory_xact_lock(82831)")
        order = cleanout.retrieve_order(conn, order_id, lock=True)
        if order is None:
            raise Problem(404, "order_missing", "Clean-out order was not found.")
        if order["state"] == OrderState.PAUSED.value:
            raise Problem(409, "order_paused",
                          "Work reporting stops while the order awaits a calibration decision.")
        if order["state"] == OrderState.SETTLED.value:
            raise Problem(409, "order_settled", "This order is already fully settled.")
        try:
            state, settled, settleable = order_state.apply_confirmation(
                order["planned_quantity"], order["settled_quantity"], data.quantity, order["state"])
        except ValueError as error:
            raise Problem(409, "report_exceeds_order", str(error)) from None
        confirmation = cleanout.insert_confirmation(conn, order_id, data.quantity, data.note, actor_id)
        cleanout.settle_order(conn, order_id, state, settled, settleable)
        cleanout.insert_event(conn, order["run_id"], order_id,
                              "work.confirmed" if state != OrderState.SETTLED.value else "work.settled",
                              state, {"quantity": float(data.quantity), "settled": settled,
                                      "action_seq": confirmation["action_seq"]}, actor_id)
        audit.record(conn, actor_id, "cleanout.confirmed", order_id,
                     {"quantity": float(data.quantity), "state": state})
    return read_order(order_id)
