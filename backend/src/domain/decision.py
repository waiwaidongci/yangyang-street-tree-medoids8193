"""Handoff criterion for 行道树树池雨后排水巡线."""


RULE = {"metric": 'holdout_p90_profile_distance', "operator": '<=', "threshold": 0.50,
        "success_action": 'release_tree_basin_patrol_stops', "fallback_action": 'repeat_basin_depth_measurement'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value <= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
