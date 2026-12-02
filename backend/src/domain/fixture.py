"""Generate synthetic post-rain depth readings on six street segments."""
import numpy as np


PROFILES = ((32, 5, 2, 12), (79, 49, 16, 43), (105, 91, 72, 78))


# The six borrowed staff gauges rotate across the sample streets, as in the field log.
GAUGES = ("staff-a", "staff-b", "staff-c", "staff-d", "staff-e", "staff-f")


def sample_rows():
    rng = np.random.default_rng(82029)
    rows = []
    for i in range(180):
        bases = PROFILES[(i // 6 + i % 6) % len(PROFILES)]
        readings = rng.normal(bases, (2, 1.5, 1.2, 2.5))
        if i % 31 == 11:
            readings = rng.normal((66, 54, 41, 13), (2, 1.5, 1.2, 2.5))
        initial, after_ten, after_thirty, cover = map(float, readings)
        segment = i % 6
        rows.append({
            "id": f"ql-basin-{i + 1:03d}",
            "street_segment": f"QL-{segment + 1}",
            "chainage_m": float(25 + 103 * (i // 6)),
            "initial_water_mm": round(initial, 3),
            "water_10min_mm": round(min(initial, max(0, after_ten)), 3),
            "water_30min_mm": round(min(initial, max(0, min(after_ten, after_thirty))), 3),
            "grate_cover_pct": round(cover, 3),
            "gauge_id": GAUGES[segment],
        })
    return rows
