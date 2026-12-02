"""Late staff-gauge calibration corrections for one imported rain batch.

A correction is recorded against the dataset, not a single run, because every run of that
rain event shares the borrowed gauges. It waits in ``pending``; the moment it is confirmed
its ``action_seq`` comes from the same sequence as work confirmations. Confirmation of the
newest correction pins the gauge, and each affected succeeded run is recomputed under the
latest pins. Open clean-out orders of those runs are paused and reporting stops; only when
every scenario of the recomputed run still qualifies does an order resume. Work confirmed
before the pause keeps its quantity — settlement is frozen, never clawed back.
"""
from src.database import pool
from src.domain import order_state, scenarios
from src.enums import OrderState
from src.errors import Problem
from src.models import audit, cleanout, datasets, runs
from src.services import compute


def record_correction(dataset_id, data, actor_id):
    with pool.connection() as conn:
        dataset = datasets.retrieve(conn, dataset_id)
        if dataset is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        gauges = set(scenarios.observed_gauges(dataset["rows"]))
        if data.gauge_id not in gauges:
            raise Problem(422, "unknown_gauge", "No observation in this batch came from that gauge.")
        candidates = _candidate_offsets(conn, dataset["id"])
        # The offset being replaced is either a declared candidate, the nominal zero, or
        # the offset already pinned by an earlier confirmed correction for this gauge.
        active = cleanout.active_pins(conn, dataset["id"])
        allowed = candidates.get(data.gauge_id, set()) | {0.0} | {active.get(data.gauge_id, 0.0)}
        if data.previous_offset_mm not in allowed:
            raise Problem(422, "unknown_previous_offset",
                          "The offset being corrected was not one of this gauge's candidate or nominal zero points.")
        pending = cleanout.insert_correction(
            conn, dataset_id, data.gauge_id, data.previous_offset_mm, data.corrected_offset_mm,
            data.note, actor_id)
        audit.record(conn, actor_id, "calibration.recorded", dataset_id,
                     {"gauge_id": data.gauge_id, "corrected_offset_mm": data.corrected_offset_mm})
    return _correction(correction=pending, impacts=[])


def _candidate_offsets(conn, dataset_id):
    """Candidate zero points per gauge, read from the parameters of this batch's runs."""
    candidates = {}
    for row in conn.execute("SELECT parameters FROM runs WHERE dataset_id=%s", (dataset_id,)).fetchall():
        for gauge in row["parameters"].get("gauges", []):
            values = sorted(float(value) for value in gauge["offsets_mm"])
            candidates.setdefault(gauge["gauge_id"], set()).update(values)
    return {gauge: values for gauge, values in candidates.items()}


def _correction(correction, impacts):
    return {
        "id": correction["id"], "dataset_id": correction["dataset_id"],
        "gauge_id": correction["gauge_id"],
        "previous_offset_mm": float(correction["previous_offset_mm"]),
        "corrected_offset_mm": float(correction["corrected_offset_mm"]),
        "note": correction["note"], "state": correction["state"],
        "action_seq": correction["action_seq"],
        "created_at": correction["created_at"], "confirmed_at": correction["confirmed_at"],
        "impacts": [
            {"run_id": impact["run_id"], "outcome": impact["outcome"],
             "gate_eligible": impact["gate_eligible"], "action_seq": impact["action_seq"],
             "detail": impact["detail"]}
            for impact in impacts
        ],
    }


def confirm_correction(correction_id, actor_id):
    """Confirm a pending correction and let the latest calibration govern every open order."""
    with pool.connection() as conn:
        # Serialize confirmation against work reports so the shared clock never interleaves.
        conn.execute("SELECT pg_advisory_xact_lock(82831)")
        correction = cleanout.retrieve_correction(conn, correction_id)
        if correction is None:
            raise Problem(404, "correction_missing", "Calibration correction was not found.")
        if correction["state"] != "pending":
            raise Problem(409, "correction_finalized",
                          "This calibration correction was already confirmed or superseded.")
        dataset = datasets.retrieve(conn, correction["dataset_id"])
        action_seq = cleanout.next_action_seq(conn)
        confirmed = cleanout.confirm_correction(conn, correction_id, actor_id, action_seq)
        if confirmed is None:
            raise Problem(409, "correction_finalized", "This calibration correction was already decided.")
        pins = cleanout.active_pins(conn, dataset["id"])
        outcomes = compute.recompute_for_dataset(conn, dataset, pins)
        impacts = []
        for run, report, failure in outcomes:
            revised_basis = _revised_basis(run, report, pins) if report is not None else {}
            outcome, detail = _apply_recalculation(conn, run, report, failure, pins, revised_basis, correction_id)
            gate_eligible = bool(report and report["handoff"]["eligible"])
            if report is not None:
                runs.revise(conn, run["id"], report)
            cleanout.insert_impact(conn, correction_id, run["id"], action_seq,
                                   outcome, gate_eligible, report,
                                   {"failure": failure, "pins": pins, **detail})
            impacts.append({"run_id": run["id"], "outcome": outcome,
                            "gate_eligible": gate_eligible, "action_seq": action_seq,
                            "detail": {"failure": failure, "pins": pins, **detail}})
            audit.record(conn, actor_id,
                         "cleanout.calibration_paused" if outcome == "paused" else "cleanout.calibration_resumed",
                         run["id"], {"correction_id": str(correction_id), "pins": pins})
        audit.record(conn, actor_id, "calibration.confirmed", correction_id,
                     {"gauge_id": correction["gauge_id"], "runs": len(outcomes), "pins": pins})
    return _correction(correction=confirmed, impacts=impacts)


def _apply_recalculation(conn, run, report, failure, pins, revised_basis, correction_id):
    """Recompute one run and pause or resume its open orders. Returns ``(outcome, detail)``."""
    orders = cleanout.lock_open_orders(conn, run["id"])
    if failure is not None or report is None:
        reason = failure or "Recalculation failed under the latest calibration."
        for order in orders:
            _pause(conn, order, reason, correction_id)
        return "paused", reason
    eligible = report["handoff"]["eligible"]
    qualifying = {record["id"] for record in report.get("candidates", [])
                  if record.get("qualifies_all_scenarios")}
    if not eligible:
        reason = "Worst gauge-offset scenario missed the review gate under the latest calibration."
        for order in orders:
            _pause(conn, order, reason, correction_id)
        return "paused", reason
    resumed = 0
    stayed_paused = 0
    for order in orders:
        basis = revised_basis.get(order["basin_id"])
        if basis is not None:
            cleanout.update_basis(conn, order["id"], basis)
        if order["basin_id"] not in qualifying:
            if order["state"] != OrderState.PAUSED.value:
                _pause(conn, order, "Pool no longer qualifies under every calibration scenario.", correction_id)
            stayed_paused += 1
        elif order["state"] == OrderState.PAUSED.value:
            settleable = order_state.settleable(order["planned_quantity"], order["settled_quantity"], "resumed")
            cleanout.set_order_state(conn, order["id"], "resumed", settleable, None, correction_id)
            cleanout.insert_event(conn, run["id"], order["id"], "order.resumed", "resumed",
                                  {"pins": pins, "settled_quantity": float(order["settled_quantity"])}, None)
            resumed += 1
    detail = {"qualifying_basins": sorted(qualifying), "resumed_orders": resumed,
              "orders_still_paused": stayed_paused}
    # Opening and reporting stay paused as long as any open order cannot requalify.
    outcome = "paused" if stayed_paused else "resumed"
    return outcome, detail


def _revised_basis(run, report, pins):
    """Rebuild each qualifying pool's read-back evidence from the recomputed report."""
    handoff = report["handoff"]
    evidence = {}
    for record in report.get("candidates", []):
        evidence[record["id"]] = {
            "run_id": str(run["id"]),
            "dataset_id": str(run["dataset_id"]),
            "dataset_sha256": report["dataset_sha256"],
            "gate": {"metric": handoff["metric"], "threshold": handoff["threshold"],
                     "observed": handoff["observed"], "eligible": handoff["eligible"],
                     "scenario_count": handoff.get("scenario_count"),
                     "scenarios": handoff.get("scenarios")},
            "calibration_pins": report.get("calibration_pins", {}),
            "scenario_offsets": {item["scenario"]: item["offsets"] for item in report["scenarios"]},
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
            "recomputed_after_correction": True,
        }
    return evidence


def _pause(conn, order, reason, correction_id=None):
    settleable = order_state.settleable(order["planned_quantity"], order["settled_quantity"], "paused")
    cleanout.set_order_state(conn, order["id"], "paused", settleable, reason, correction_id)
    cleanout.insert_event(conn, order["run_id"], order["id"], "order.paused", "paused",
                          {"reason": reason, "settled_quantity": float(order["settled_quantity"])}, None)


def latest(run_id):
    with pool.connection() as conn:
        run = runs.retrieve(conn, run_id)
        if run is None:
            raise Problem(404, "run_missing", "Run was not found.")
        impact = cleanout.latest_impact(conn, run_id)
    if impact is None:
        return {"run_id": run_id, "last_calibration": None}
    return {"run_id": run_id, "last_calibration": {
        "correction_id": impact["correction_id"], "outcome": impact["outcome"],
        "gate_eligible": impact["gate_eligible"], "action_seq": impact["action_seq"],
        "detail": impact["detail"], "created_at": impact["created_at"],
    }}
