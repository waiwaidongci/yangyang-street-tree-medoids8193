"""Prioritize rereads, then order selected stops within each street segment."""
from collections import defaultdict, deque


def plan(records, capacity):
    outliers = defaultdict(deque)
    for row in sorted(records, key=lambda item: (-item["profile_distance"], item["id"])):
        if row["review"]:
            outliers[row["street_segment"]].append(row)
    representatives = sorted(
        (row for row in records if row["is_reference"]),
        key=lambda row: (-row["water_30min_mm"], row["id"]),
    )
    selected = []
    while len(selected) < capacity and outliers:
        # The first pass can give each affected road one stop before returning to it.
        for segment in sorted(outliers, key=lambda road: (-outliers[road][0]["profile_distance"], road)):
            selected.append(outliers[segment].popleft())
            if not outliers[segment]:
                del outliers[segment]
            if len(selected) == capacity:
                break
    selected_ids = {row["id"] for row in selected}
    repeat_checks = (row for row in representatives if row["id"] not in selected_ids)
    selected.extend(list(repeat_checks)[:max(0, capacity - len(selected))])

    items = []
    previous = {}
    span_m = 0.0
    for row in sorted(selected, key=lambda value: (value["street_segment"], value["chainage_m"], value["id"])):
        segment = row["street_segment"]
        chainage = row["chainage_m"]
        if segment in previous:
            span_m += chainage - previous[segment]
        previous[segment] = chainage
        items.append({
            "id": row["id"], "street_segment": segment, "chainage_m": chainage,
            "basin_profile": row["basin_profile"], "reference_basin_id": row["reference_basin_id"],
            "reason": "off_profile_reread" if row["review"] else "reference_pairing",
        })
    eligible = sum(1 for row in records if row["review"] or row["is_reference"])
    return {
        "items": items,
        "capacity_unit": "basin_stops",
        "eligible_stops": eligible,
        "deferred_stops": eligible - len(items),
        "segment_count": len(previous),
        "within_segment_chainage_span_m": round(span_m, 3),
    }
