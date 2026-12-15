from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from gcstorage import columns as col
from gcstorage.chira import (
    CURTAILMENT_COLUMN,
    METRICS,
    ChiraInputs,
    central_plant,
    central_policies,
    headline_limits,
    headline_summary,
    run_keys,
    run_one,
)
from gcstorage.chira_forecast import forecast_diagnostic
from gcstorage.chira_metrics import TOTAL_LABEL
from gcstorage.config import ChiraConfig, load_chira_config
from gcstorage.official import MONTH_LABEL

CONFIG = load_chira_config(Path("configs/chira.yaml"))


def small_config(**storage: object) -> ChiraConfig:
    data = CONFIG.model_dump()
    data["storage"].update(
        {"energy_mwh": [300.0, 400.0], "central_energy_mwh": 400.0, "pump_mw": 60.0},
        **storage,
    )
    data["storage"]["turbine_mw"] = 50.0
    return ChiraConfig.model_validate(data)


def synthetic_inputs(days: int = 40) -> ChiraInputs:
    index = pd.date_range("2025-03-01", periods=days * 24, freq="1h", tz="UTC", name=col.TIME_INDEX)
    midday = (index.hour >= 11) & (index.hour <= 16)
    rng = np.random.default_rng(0)
    conditions = pd.DataFrame(
        {
            CURTAILMENT_COLUMN: np.where(midday, rng.uniform(0, 80, len(index)), 0.0),
            "thermal": 300.0,
            "thermal_floor": 200.0,
        },
        index=index,
    )
    thermal = pd.DataFrame(
        {name: 75.0 for name in col.THERMAL}, index=index, columns=list(col.THERMAL)
    )
    factors = pd.DataFrame(
        {name: rate for name, rate in zip(col.THERMAL, [0.7, 1.1, 0.6, 0.9], strict=True)},
        index=index,
    )
    shapes = {shape: conditions for shape in CONFIG.shapes}
    return ChiraInputs(shapes, thermal, factors)


def test_shipped_config_uses_the_published_ratings() -> None:
    assert CONFIG.storage.energy_mwh == (3200.0, 3500.0, 3600.0)
    assert (CONFIG.storage.pump_mw, CONFIG.storage.turbine_mw) == (220.0, 200.0)
    assert CONFIG.scenarios[0].rule == "above_floor"
    assert CONFIG.scenarios[0].floor_relaxation_mw == 0.0


def test_central_values_must_be_swept() -> None:
    with pytest.raises(ValidationError, match="central_efficiency"):
        small_config(central_efficiency=0.9)


def test_grid_crosses_headline_and_runs_other_scenarios_once_per_policy() -> None:
    keys = run_keys(CONFIG)
    headline = [key for key in keys if key.scenario == CONFIG.scenarios[0].name]
    assert len(headline) == 3 * 3 * 3 * 3
    others = [key for key in keys if key not in headline]
    assert len(others) == (len(CONFIG.scenarios) - 1) * len(CONFIG.policies)
    assert {key.shape for key in others} == {CONFIG.shapes[0]}


def test_run_one_reports_months_and_total_with_its_key() -> None:
    config = small_config()
    key = run_keys(config)[0]
    metrics = run_one(key, synthetic_inputs(), config)
    assert list(metrics[MONTH_LABEL]) == ["2025-03", "2025-04", TOTAL_LABEL]
    assert set(METRICS) <= set(metrics.columns)
    assert (metrics["scenario"] == key.scenario).all()
    total = metrics.set_index(MONTH_LABEL).loc[TOTAL_LABEL]
    assert total["displaced_gwh"] > 0
    expected_pro_rata = total["displaced_gwh"] * 1000 * np.mean([0.7, 1.1, 0.6, 0.9])
    assert total["co2_avoided_pro_rata_t"] == pytest.approx(expected_pro_rata)
    assert total["co2_avoided_most_emitting_first_t"] >= total["co2_avoided_pro_rata_t"]


def test_relaxing_the_floor_never_reduces_displacement() -> None:
    config = small_config()
    inputs = synthetic_inputs()
    keys = {
        key.scenario: key
        for key in run_keys(config)
        if key.policy == "perfect"
        and key.shape == config.shapes[0]
        and key.energy_mwh == config.storage.central_energy_mwh
        and key.efficiency == config.storage.central_efficiency
    }
    base = run_one(keys["headline"], inputs, config).set_index(MONTH_LABEL)
    relaxed = run_one(keys["must_run_relaxed_60mw"], inputs, config).set_index(MONTH_LABEL)
    assert relaxed.loc[TOTAL_LABEL, "displaced_gwh"] >= base.loc[TOTAL_LABEL, "displaced_gwh"]


def test_summary_central_lies_inside_both_bands() -> None:
    config = small_config()
    inputs = synthetic_inputs(days=10)
    headline = [key for key in run_keys(config) if key.scenario == "headline"]
    keys = [key for key in headline if key.policy != "rolling"]
    runs = pd.concat([run_one(key, inputs, config) for key in keys], ignore_index=True)
    summary = headline_summary(runs, config)
    assert set(summary["policy"]) == {"greedy", "perfect"}
    assert (summary["grid_min"] <= summary["shape_min"] + 1e-9).all()
    assert (summary["shape_min"] <= summary["central"] + 1e-9).all()
    assert (summary["central"] <= summary["shape_max"] + 1e-9).all()
    assert (summary["shape_max"] <= summary["grid_max"] + 1e-9).all()


def test_central_policies_order_by_foresight_without_co2() -> None:
    config = small_config()
    conditions = synthetic_inputs(days=10).conditions[CONFIG.shapes[0]]
    table = central_policies(conditions, config)
    assert list(table.index) == list(config.policies)
    assert not any(name.startswith("co2") for name in table.columns)
    displaced = table["displaced_gwh"]
    assert displaced["perfect"] >= displaced["rolling"] - 1e-9
    assert displaced["rolling"] > 0


def test_forecast_diagnostic_runs_every_forecaster_and_greedy_equals_perfect() -> None:
    config = small_config()
    limits = headline_limits(synthetic_inputs(days=10).conditions[CONFIG.shapes[0]], config)
    table = forecast_diagnostic(limits, central_plant(config), config.forecast)
    rolling = [f"rolling_{name}" for name in ("naive", "oracle", "oracle_displaceable")]
    assert list(table.index) == ["greedy", "perfect", *rolling, "rolling_oracle_absorbable"]
    displaced = table["displaced_gwh"]
    assert displaced["perfect"] == pytest.approx(displaced["greedy"], abs=1e-9)
    assert (displaced <= displaced["perfect"] + 1e-9).all()
    balance = table["displaced_gwh"] + table["losses_gwh"] + table["end_stock_gwh"]
    assert np.allclose(table["absorbed_gwh"], balance, atol=1e-9)
