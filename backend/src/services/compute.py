import json
import logging

from src.database import pool
from src.domain import algorithm, decision, scenarios
from src.domain.contract import Parameters
from src.models import audit, cleanout, datasets, runs


logger = logging.getLogger(__name__)


def build_report(rows, parameters, pins, dataset_checksum, row_count):
    """Evaluate every gauge-offset scenario and assemble one auditable report.

    ``pins`` are confirmed calibration corrections that collapse a gauge to the latest
    zero point; without them each gauge keeps its candidate set.
    """
    corrected = {gauge: value for gauge, value in (pins or {}).items()
                 if gauge in scenarios.observed_gauges(rows)}
    result = algorithm.evaluate_scenarios(rows, parameters, corrected or None)
    if not result["records"]:
        raise ValueError("Calculation returned no observations.")
    return {
        "dataset_sha256": dataset_checksum,
        "observations": row_count,
        "parameters": parameters.model_dump(),
        "calibration_pins": {gauge: float(value) for gauge, value in corrected.items()},
        "metrics": result["metrics"],
        "scenario_count": result["scenario_count"],
        "scenarios": result["scenarios"],
        "diagnostics": {"gauge_scenarios": result["scenarios"]},
        "handoff": decision.handoff(result),
        "artifact": {"columns": list(result["records"][0]), "records": result["records"]},
        "candidates": result["candidates"],
    }


def process_one():
    with pool.connection() as conn:
        job = runs.claim(conn)
        if job is None:
            return False
        dataset = datasets.retrieve(conn, job["dataset_id"])
        pins = cleanout.active_pins(conn, job["dataset_id"])
    report = None
    failure = None
    try:
        parameters = Parameters.model_validate(job["parameters"])
        report = build_report(dataset["rows"], parameters, pins, dataset["checksum"], dataset["row_count"])
        json.dumps(report, allow_nan=False)
    except ValueError as error:
        failure = str(error)[:300]
        report = None
    except Exception:
        logger.exception("Run %s failed", job["id"])
        failure = "Calculation failed. Review the runtime log and submit a new run."
        report = None
    with pool.connection() as conn:
        saved = runs.finish(conn, job["id"], job["claim_token"], report, failure)
        if saved:
            audit.record(conn, job["created_by"], "run.failed" if failure else "run.succeeded",
                         job["id"], {"attempt": job["attempts"]})
    return True


def recompute_for_dataset(conn, dataset, pins):
    """Re-derive each succeeded run of a corrected rain batch under the latest pins.

    Returns one ``(run, report, failure)`` tuple per run. The caller decides what
    recalculation means for open orders; nothing here mutates an order.
    """
    outcomes = []
    for run in conn.execute(
        "SELECT id, parameters, report FROM runs WHERE dataset_id=%s AND state='succeeded' ORDER BY id",
        (dataset["id"],),
    ).fetchall():
        parameters = Parameters.model_validate(run["parameters"])
        try:
            report = build_report(dataset["rows"], parameters, pins,
                                  dataset["checksum"], dataset["row_count"])
            outcomes.append((run, report, None))
        except ValueError as error:
            outcomes.append((run, None, str(error)[:300]))
    return outcomes
