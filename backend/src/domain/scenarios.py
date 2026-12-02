"""Borrowed staff-gauge zero-point uncertainty expressed as deterministic scenarios."""
import itertools


DEFAULT_GAUGE = "default"
WATER_FIELDS = ("initial_water_mm", "water_10min_mm", "water_30min_mm")


def gauge_of(row):
    return row.get("gauge_id") or DEFAULT_GAUGE


def observed_gauges(rows):
    return sorted({gauge_of(row) for row in rows})


def candidate_options(rows, gauges):
    """One option list per observed gauge. Unmentioned gauges stay on the nominal zero."""
    options = {name: [0.0] for name in observed_gauges(rows)}
    for gauge in gauges or ():
        if gauge.gauge_id not in options:
            raise ValueError(f"Gauge {gauge.gauge_id} is not present in any observation.")
        options[gauge.gauge_id] = sorted(float(value) for value in gauge.offsets_mm)
    return options


def scenario_offsets(rows, gauges, max_scenarios, corrections=None):
    """All combinations of one candidate per gauge, after confirmed corrections pin a gauge.

    ``corrections`` maps gauge_id -> confirmed corrected offset. A corrected gauge loses
    its alternatives because the latest calibration now determines its zero point.
    """
    options = candidate_options(rows, gauges)
    for gauge_id, value in (corrections or {}).items():
        if gauge_id not in options:
            raise ValueError(f"Calibration correction names gauge {gauge_id}, which has no observations.")
        options[gauge_id] = [float(value)]
    ordered = sorted(options)
    combinations = list(itertools.product(*(options[name] for name in ordered)))
    if len(combinations) > max_scenarios:
        raise ValueError(
            f"{len(combinations)} gauge-offset combinations exceed the scenario cap of {max_scenarios}; "
            "drop a candidate or raise max_scenarios."
        )
    return [{"name": f"S{index + 1:02d}", "offsets": dict(zip(ordered, combination))}
            for index, combination in enumerate(combinations)]


def corrected_rows(rows, offsets):
    """Subtract the gauge's signed zero-point bias; depths cannot fall below zero."""
    adjusted = []
    for row in rows:
        bias = offsets.get(gauge_of(row), 0.0)
        adjusted.append({
            **row,
            **{field: max(0.0, float(row[field]) - bias) for field in WATER_FIELDS},
        })
    return adjusted

