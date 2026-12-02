"""Handoff criterion for 行道树树池雨后排水巡线."""


RULE = {"metric": 'holdout_p90_profile_distance', "operator": '<=', "threshold": 0.50,
        "success_action": 'release_tree_basin_patrol_stops', "fallback_action": 'repeat_basin_depth_measurement'}


def handoff(result):
    """Read the gate from the worst gauge-offset scenario.

    A single uncertain calibration must not be allowed to slip a pool through, so the
    highest holdout distance across every offset combination decides eligibility.
    """
    gate = result.get("gate")
    if gate is None:
        value = result["metrics"][RULE["metric"]]
        eligible = value <= RULE["threshold"]
        observations = None
        scenario_count = 1
    else:
        value = gate["observed"]
        eligible = bool(gate["per_scenario_eligible"])
        observations = gate
        scenario_count = result.get("scenario_count", 1)
    return {
        **RULE,
        "observed": value,
        "eligible": eligible,
        "scenario_count": scenario_count,
        "scenarios": observations,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        # Under gauge uncertainty "review" means every scenario agreed, not just one fit.
        "review_ids": [row["id"] for row in result["records"]
                       if row.get("qualifies_all_scenarios",
                                  row.get("review"))],
    }
