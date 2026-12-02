import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from src.domain import algorithm
from src.domain.contract import GaugeOffset, Parameters
from src.domain.fixture import sample_rows
from src.domain.scenarios import corrected_rows, scenario_offsets


def labelled(rows):
    for index, row in enumerate(rows):
        row["gauge_id"] = "G1" if index < 90 else "G2"
    return rows


def test_all_combinations_are_enumerated_in_stable_order():
    rows = labelled(sample_rows())
    params = Parameters(gauges=[
        {"gauge_id": "G1", "offsets_mm": [-5, 0, 5]},
        {"gauge_id": "G2", "offsets_mm": [-3, 0, 3]},
    ])
    scenarios = scenario_offsets(rows, params.gauges, params.max_scenarios)
    assert len(scenarios) == 9
    assert scenarios[0]["offsets"] == {"G1": -5.0, "G2": -3.0}
    assert scenarios[-1]["offsets"] == {"G1": 5.0, "G2": 3.0}
    assert [s["name"] for s in scenarios] == [f"S{i + 1:02d}" for i in range(9)]


def test_confirmed_correction_collapses_a_gauge_to_one_offset():
    rows = labelled(sample_rows())
    params = Parameters(gauges=[
        {"gauge_id": "G1", "offsets_mm": [-5, 0, 5]},
        {"gauge_id": "G2", "offsets_mm": [-3, 0, 3]},
    ])
    scenarios = scenario_offsets(rows, params.gauges, params.max_scenarios, {"G1": 2.0})
    assert len(scenarios) == 3
    assert all(item["offsets"]["G1"] == 2.0 for item in scenarios)


def test_scenario_cap_rejects_too_many_combinations():
    rows = labelled(sample_rows())
    params = Parameters(gauges=[
        {"gauge_id": "G1", "offsets_mm": [-5, 0, 5, 9]},
        {"gauge_id": "G2", "offsets_mm": [-3, 0, 3, 6]},
    ], max_scenarios=8)
    with pytest.raises(ValueError):
        scenario_offsets(rows, params.gauges, params.max_scenarios)


def test_correction_never_produces_negative_depth():
    rows = [{"id": "a", "street_segment": "S", "chainage_m": 0.0, "initial_water_mm": 4.0,
             "water_10min_mm": 2.0, "water_30min_mm": 1.0, "grate_cover_pct": 10.0,
             "gauge_id": "G1"}]
    adjusted = corrected_rows(rows, {"G1": 9.0})
    assert adjusted[0]["initial_water_mm"] == 0.0
    assert adjusted[0]["water_30min_mm"] == 0.0


def test_every_scenario_is_a_full_fit_and_gate_is_worst_case():
    rows = labelled(sample_rows())
    params = Parameters(gauges=[
        {"gauge_id": "G1", "offsets_mm": [-5, 0, 5]},
        {"gauge_id": "G2", "offsets_mm": [-3, 0, 3]},
    ])
    result = algorithm.evaluate_scenarios(rows, params)
    assert result["scenario_count"] == 9
    assert len(result["scenarios"]) == 9
    worst = max(item["metrics"]["holdout_p90_profile_distance"] for item in result["scenarios"])
    assert result["gate"]["observed"] == pytest.approx(worst)
    assert result["gate"]["per_scenario_eligible"] == (worst <= 0.50)


def test_candidates_require_both_distance_and_residual_in_every_scenario():
    rows = labelled(sample_rows())
    params = Parameters(gauges=[
        {"gauge_id": "G1", "offsets_mm": [-5, 0, 5]},
        {"gauge_id": "G2", "offsets_mm": [-3, 0, 3]},
    ])
    result = algorithm.evaluate_scenarios(rows, params)
    assert result["candidates"], "fixture deliberately contains off-profile wet pools"
    for candidate in result["candidates"]:
        assert candidate["qualifies_all_scenarios"] is True
        assert candidate["block_reasons"] == ""
        for item in candidate["scenarios"]:
            assert item["profile_distance"] > item["profile_distance_limit"]
            assert item["water_30min_mm"] > item["reference_water_30min_mm"]
    for record in result["records"]:
        if not record["qualifies_all_scenarios"]:
            assert record["block_reasons"]


def test_gauge_offset_contract_bounds_and_distinctness():
    with pytest.raises(Exception):
        GaugeOffset(gauge_id="G1", offsets_mm=[0, 90])
    with pytest.raises(Exception):
        GaugeOffset(gauge_id="G1", offsets_mm=[3, 3])
