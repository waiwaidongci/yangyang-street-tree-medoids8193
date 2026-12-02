"""Group observed street basins around actual reference stops."""
import numpy as np
from scipy.spatial.distance import cdist
from sklearn.preprocessing import RobustScaler

from src.domain.numeric import matrix, number
from src.domain.scenarios import corrected_rows, scenario_offsets


READINGS = ("initial_water_mm", "water_10min_mm", "water_30min_mm", "grate_cover_pct")
RADIUS_FIELDS = ("initial_water_mm", "grate_cover_pct", "drained_10min_fraction", "drained_30min_fraction")
REFERENCE_LIMIT = 220
GATE_THRESHOLD = 0.50


def build_medoids(distances, count):
    """Build greedily, then exchange one reference point at a time."""
    medoids = [int(distances.sum(axis=0).argmin())]
    nearest = distances[:, medoids[0]]
    while len(medoids) < count:
        trial_costs = np.minimum(nearest[:, None], distances).sum(axis=0)
        trial_costs[medoids] = np.inf
        best = int(trial_costs.argmin())
        medoids.append(best)
        nearest = np.minimum(nearest, distances[:, best])

    swaps = 0
    for _ in range(40):
        best_cost = float(distances[:, medoids].min(axis=1).sum()) - 1e-8
        replacement = None
        for position in range(count):
            unchanged = [index for i, index in enumerate(medoids) if i != position]
            nearest_unchanged = distances[:, unchanged].min(axis=1)
            trial_costs = np.minimum(nearest_unchanged[:, None], distances).sum(axis=0)
            trial_costs[medoids] = np.inf
            candidate = int(trial_costs.argmin())
            if trial_costs[candidate] < best_cost:
                best_cost = float(trial_costs[candidate])
                replacement = position, candidate
        if replacement is None:
            break
        position, candidate = replacement
        medoids[position] = candidate
        swaps += 1
    return medoids, swaps


def evaluate(rows, params, offsets=None, scenario=None):
    """Cluster one gauge-offset scenario.

    ``offsets`` applies a signed zero-point bias per gauge before the drainage ratios
    are computed; the observations themselves are never rewritten in the batch.
    """
    adjusted = corrected_rows(rows, offsets or {})
    readings = matrix(adjusted, READINGS)
    initial, after_ten, after_thirty, cover = readings.T
    if np.any(after_thirty > after_ten) or np.any(after_ten > initial):
        raise ValueError("Water depth increased during an observation; check rain-free readings and measurement order.")
    positive = initial > 0
    drained_ten = np.divide(initial - after_ten, initial, out=np.ones_like(initial), where=positive)
    drained_thirty = np.divide(initial - after_thirty, initial, out=np.ones_like(initial), where=positive)
    features = np.column_stack((initial, cover, drained_ten, drained_thirty))

    ordered = np.array(sorted(range(len(rows)), key=lambda i: rows[i]["id"]))
    shuffled = np.random.default_rng(14603).permutation(ordered)
    holdout = shuffled[::5]
    reference = np.delete(shuffled, np.s_[::5])[:REFERENCE_LIMIT]
    if len(np.unique(features[reference], axis=0)) < params.profile_count:
        raise ValueError("Fewer distinct tree-pool readings than requested profiles; sample additional conditions.")
    scaled = RobustScaler().fit(features[reference]).transform(features)
    distances = cdist(scaled[reference], scaled[reference])
    local_medoids, swaps = build_medoids(distances, params.profile_count)
    medoids = sorted(reference[local_medoids].tolist(), key=lambda i: (after_thirty[i], rows[i]["id"]))
    assigned_distances = cdist(scaled, scaled[medoids])
    assignment = assigned_distances.argmin(axis=1)
    closest = assigned_distances.min(axis=1)
    review_cutoff = max(0.32, float(1.8 * np.quantile(closest[reference], 0.90)))
    labels = [f"P{ordinal + 1}" for ordinal in range(len(medoids))]
    records = []
    for i, row in enumerate(rows):
        group = int(assignment[i])
        representative = medoids[group]
        records.append({
            "id": row["id"], "basin_profile": labels[group], "reference_basin_id": rows[representative]["id"],
            "street_segment": row["street_segment"], "chainage_m": row["chainage_m"],
            "water_30min_mm": number(after_thirty[i]), "drained_30min_pct": number(drained_thirty[i] * 100),
            "profile_distance": number(closest[i]), "is_reference": i == representative,
            "reference_water_30min_mm": number(after_thirty[representative]),
            "profile_distance_limit": number(review_cutoff),
            "review": bool(closest[i] > review_cutoff),
        })
    return {
        "scenario": scenario,
        "gauge_offsets": {name: number(value) for name, value in (offsets or {}).items()},
        "metrics": {
            "holdout_p90_profile_distance": number(np.quantile(closest[holdout], 0.90)),
            "holdout_off_profile_share": number(np.mean(closest[holdout] > review_cutoff)),
            "reference_profile_count": len(medoids),
        },
        "diagnostics": {
            "fit_rows": len(reference), "holdout_rows": len(holdout), "swap_count": swaps,
            "resampling_seed": 14603, "scaled_fields": list(RADIUS_FIELDS),
            "off_profile_cutoff": number(review_cutoff),
            "medoids": [
                {"basin_profile": label, "id": rows[i]["id"], "retained_depth_30min_mm": number(after_thirty[i])}
                for label, i in zip(labels, medoids)
            ],
        },
        "records": records,
    }


def evaluate_scenarios(rows, params, corrections=None):
    """Cluster every gauge-offset combination and retain per-pool worst-case evidence.

    Each scenario is a full independent fit. A pool qualifies for a clean-out order only
    when *every* scenario puts it beyond its own representative's distance limit *and*
    keeps its own 30-minute residual above that representative's. The scenario whose holdout
    metric is worst governs the handoff gate, because one offset possibility cannot be
    assumed away.
    """
    scenarios = scenario_offsets(rows, params.gauges, params.max_scenarios, corrections)
    runs = [evaluate(rows, params, scenario["offsets"], scenario["name"]) for scenario in scenarios]
    gate = max(run["metrics"]["holdout_p90_profile_distance"] for run in runs)
    records, candidates = [], []
    for index, row in enumerate(rows):
        per_scenario = []
        reasons = set()
        is_reference = False
        for run in runs:
            record = run["records"][index]
            is_reference = is_reference or record["is_reference"]
            # Beyond distance means beyond the aperture its own representative's pool defined.
            over_distance = record["profile_distance"] > record["profile_distance_limit"]
            # Residual means the water still standing after 30 minutes, one scenario at a time.
            over_reference = record["water_30min_mm"] > record["reference_water_30min_mm"]
            if not over_distance:
                reasons.add("within_distance")
            if not over_reference:
                reasons.add("not_above_reference")
            per_scenario.append({
                "scenario": run["scenario"], "basin_profile": record["basin_profile"],
                "reference_basin_id": record["reference_basin_id"],
                "profile_distance": record["profile_distance"],
                "profile_distance_limit": record["profile_distance_limit"],
                "water_30min_mm": record["water_30min_mm"],
                "reference_water_30min_mm": record["reference_water_30min_mm"],
                "qualified": over_distance and over_reference,
            })
        worst = max(per_scenario, key=lambda item: (item["profile_distance"], item["scenario"]))
        worst_run = next(run for run in runs if run["scenario"] == worst["scenario"])
        # A clean-out order needs every offset scenario to agree; one plausible calibration
        # that puts the pool back inside its profile withholds the order.
        qualifies = not reasons
        blocked = sorted({item["scenario"] for item in per_scenario if not item["qualified"]})
        record = {
            "id": row["id"], "basin_profile": worst["basin_profile"],
            "reference_basin_id": worst["reference_basin_id"],
            "street_segment": row["street_segment"], "chainage_m": row["chainage_m"],
            "water_30min_mm": worst["water_30min_mm"],
            "drained_30min_pct": worst_run["records"][index]["drained_30min_pct"],
            "profile_distance": worst["profile_distance"],
            "profile_distance_limit": worst["profile_distance_limit"],
            "reference_water_30min_mm": worst["reference_water_30min_mm"],
            "worst_scenario": worst["scenario"], "is_reference": is_reference,
            "review": worst["profile_distance"] > worst["profile_distance_limit"],
            "qualifies_all_scenarios": qualifies,
            "blocked_scenarios": blocked,
            "block_reasons": ",".join(sorted(reasons)),
        }
        records.append(record)
        if qualifies:
            candidates.append({**record, "scenarios": per_scenario})
    worst_run = max(runs, key=lambda run: run["metrics"]["holdout_p90_profile_distance"])
    return {
        "metrics": worst_run["metrics"],
        "scenario_count": len(runs),
        "scenarios": [
            {"scenario": run["scenario"], "offsets": run["gauge_offsets"], "metrics": run["metrics"],
             "off_profile_cutoff": run["diagnostics"]["off_profile_cutoff"]}
            for run in runs
        ],
        "gate": {"metric": "holdout_p90_profile_distance", "threshold": GATE_THRESHOLD,
                 "observed": number(gate), "per_scenario_eligible": gate <= GATE_THRESHOLD,
                 "worst_scenario": worst_run["scenario"]},
        "records": records,
        "candidates": candidates,
    }
