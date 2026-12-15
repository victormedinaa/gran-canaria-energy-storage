"""Composition root of the Salto de Chira counterfactual: inputs, run grid and summaries.

Counterfactual: Salto de Chira is not operating. Every result here is what a plant with its
published ratings would have done on the observed Gran Canaria system, with curtailment
calibrated to official monthly totals.
"""

import logging
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Final

import pandas as pd

from gcstorage import columns as col
from gcstorage.cache import RawCache
from gcstorage.chira_metrics import TOTAL_LABEL, Co2Valuation, dispatch_metrics, spill_by_floor_gap
from gcstorage.config import ChiraConfig, ForecastConfig, RunConfig, ScenarioConfig, load_config
from gcstorage.emissions import CanaryEmissionFactors, co2_avoided, hourly_factors
from gcstorage.forecast import PersistenceClimatology
from gcstorage.official import MONTH_LABEL
from gcstorage.pipeline import calibrated_hourly_file, days_of, load_hourly, source_routes
from gcstorage.policies import (
    GreedyPolicy,
    PerfectForesightPolicy,
    RollingPolicy,
    StoragePolicy,
)
from gcstorage.provenance import NO_SAMPLING, write_run_metadata
from gcstorage.sources import build_generation_source
from gcstorage.storage import DispatchLimits, StorageSpec, check_dispatch, dispatch_limits

logger = logging.getLogger(__name__)

CURTAILMENT_COLUMN: Final = "curtailment_central"
RESIDUAL_SPILL_FILE: Final = "residual_spill_by_floor_gap.csv"
KEY_COLUMNS: Final = ("scenario", "shape", "policy", "energy_mwh", "efficiency")
METRICS: Final = (
    "absorbed_gwh",
    "displaced_gwh",
    "co2_avoided_pro_rata_t",
    "co2_avoided_most_emitting_first_t",
    "equivalent_cycles",
    "losses_gwh",
    "available_gwh",
    "spilled_pump_limited_gwh",
    "spilled_reservoir_full_gwh",
    "displaceable_gwh",
    "end_stock_gwh",
)


@dataclass(frozen=True)
class RunKey:
    """One point of the run grid."""

    scenario: str
    shape: str
    policy: str
    energy_mwh: float
    efficiency: float


@dataclass(frozen=True)
class ChiraInputs:
    """Hourly conditions per shape, thermal output per technology and CO2 factors."""

    conditions: Mapping[str, pd.DataFrame]
    thermal: pd.DataFrame
    factors: pd.DataFrame


def build_policy(name: str, forecast: ForecastConfig) -> StoragePolicy:
    """Return the policy registered under ``name``."""
    if name == "greedy":
        return GreedyPolicy()
    if name == "perfect":
        return PerfectForesightPolicy()
    return RollingPolicy(naive_forecaster(forecast), forecast.horizon_hours)


def naive_forecaster(forecast: ForecastConfig) -> PersistenceClimatology:
    """Return the forecaster the rolling policy plans on."""
    return PersistenceClimatology(forecast.persistence_weight, forecast.climatology_days)


def central_plant(config: ChiraConfig) -> StorageSpec:
    """Return the plant at central storage and efficiency."""
    return StorageSpec(
        config.storage.central_energy_mwh,
        config.storage.pump_mw,
        config.storage.turbine_mw,
        config.storage.central_efficiency,
    )


def headline_limits(conditions: pd.DataFrame, config: ChiraConfig) -> DispatchLimits:
    """Return the plant's hourly limits on ``conditions`` under the headline scenario."""
    headline = config.scenarios[0]
    return dispatch_limits(
        conditions, CURTAILMENT_COLUMN, headline.rule, headline.floor_relaxation_mw
    )


def load_chira_inputs(config: ChiraConfig) -> ChiraInputs:
    """Read the calibrated conditions, observed thermal output and CO2 factors.

    Raises
    ------
    FileNotFoundError
        If a calibrated conditions file is missing; run ``gcstorage compare-official``.
    """
    run = load_config(config.run_config)
    conditions: dict[str, pd.DataFrame] = {
        shape: _read_conditions(config, run, shape) for shape in config.shapes
    }
    index = pd.DatetimeIndex(next(iter(conditions.values())).index)
    source = build_generation_source(source_routes(run.data), run.data.cache_dir)
    observed = load_hourly(source, days_of(run.data)).reindex(index)
    archive = CanaryEmissionFactors(RawCache(run.data.cache_dir))
    yearly = {year: archive.factors(year) for year in sorted(set(index.year))}
    thermal = observed[list(col.THERMAL)].fillna(0.0)
    return ChiraInputs(conditions, thermal, hourly_factors(index, yearly))


def _read_conditions(config: ChiraConfig, run: RunConfig, shape: str) -> pd.DataFrame:
    path = config.conditions_dir / calibrated_hourly_file(shape, run.calibration_shape)
    frame = pd.read_csv(path, index_col=0, parse_dates=True)
    frame.index = pd.DatetimeIndex(frame.index, name=col.TIME_INDEX)
    return frame


def run_keys(config: ChiraConfig) -> list[RunKey]:
    """Return the headline grid followed by the scenario runs at central values."""
    headline, *others = config.scenarios
    sweep = config.storage
    keys = [
        RunKey(headline.name, shape, policy, energy, efficiency)
        for shape in config.shapes
        for policy in config.policies
        for energy in sweep.energy_mwh
        for efficiency in sweep.round_trip_efficiency
    ]
    keys += [
        RunKey(
            scenario.name,
            config.shapes[0],
            policy,
            sweep.central_energy_mwh,
            sweep.central_efficiency,
        )
        for scenario in others
        for policy in config.policies
    ]
    return keys


def run_one(key: RunKey, inputs: ChiraInputs, config: ChiraConfig) -> pd.DataFrame:
    """Dispatch one grid point and return its monthly and total metrics with key columns."""
    scenario = _scenario(config, key.scenario)
    limits = dispatch_limits(
        inputs.conditions[key.shape],
        CURTAILMENT_COLUMN,
        scenario.rule,
        scenario.floor_relaxation_mw,
    )
    plant = StorageSpec(
        key.energy_mwh, config.storage.pump_mw, config.storage.turbine_mw, key.efficiency
    )
    dispatch = build_policy(key.policy, config.forecast).dispatch(limits, plant)
    check_dispatch(dispatch, limits, plant)
    metrics = dispatch_metrics(dispatch, limits, plant, valuations(inputs))
    for name, value in reversed(asdict(key).items()):
        metrics.insert(0, name, value)
    return metrics.reset_index(names=MONTH_LABEL)


def central_policies(conditions: pd.DataFrame, config: ChiraConfig) -> pd.DataFrame:
    """Return each policy's total metrics at central storage and efficiency, without CO2.

    Runs the headline scenario on ``conditions`` only; the smoke command uses it on the
    sample week, which has no emission data.
    """
    limits = headline_limits(conditions, config)
    plant = central_plant(config)
    totals = {}
    for name in config.policies:
        dispatch = build_policy(name, config.forecast).dispatch(limits, plant)
        check_dispatch(dispatch, limits, plant)
        totals[name] = dispatch_metrics(dispatch, limits, plant, {}).loc[TOTAL_LABEL]
    return pd.DataFrame(totals).T.rename_axis("policy")


def valuations(inputs: ChiraInputs) -> dict[str, Co2Valuation]:
    """Return the pro-rata and most-emitting-first CO2 valuations of displaced thermal MW."""

    def pro_rata(displaced: pd.Series) -> pd.Series:
        return co2_avoided(displaced, inputs.thermal, inputs.factors, "pro_rata")

    def most_emitting_first(displaced: pd.Series) -> pd.Series:
        return co2_avoided(displaced, inputs.thermal, inputs.factors, "most_emitting_first")

    return {"pro_rata": pro_rata, "most_emitting_first": most_emitting_first}


def _scenario(config: ChiraConfig, name: str) -> ScenarioConfig:
    return next(scenario for scenario in config.scenarios if scenario.name == name)


def headline_summary(runs: pd.DataFrame, config: ChiraConfig) -> pd.DataFrame:
    """Return each policy's total per metric with its uncertainty bands.

    ``central`` is the first shape at central storage and efficiency, ``grid_min`` and
    ``grid_max`` span every headline run, ``shape_min`` and ``shape_max`` span the shapes at
    central storage and efficiency.
    """
    totals = runs[
        (runs[MONTH_LABEL] == TOTAL_LABEL) & (runs["scenario"] == config.scenarios[0].name)
    ]
    central = totals[
        (totals["energy_mwh"] == config.storage.central_energy_mwh)
        & (totals["efficiency"] == config.storage.central_efficiency)
    ]
    rows = []
    for policy, group in totals.groupby("policy", sort=False):
        at_central = central[central["policy"] == policy]
        for metric in METRICS:
            reference = at_central.loc[at_central["shape"] == config.shapes[0], metric]
            rows.append(
                {
                    "policy": policy,
                    "metric": metric,
                    "central": float(reference.iloc[0]),
                    "grid_min": float(group[metric].min()),
                    "grid_max": float(group[metric].max()),
                    "shape_min": float(at_central[metric].min()),
                    "shape_max": float(at_central[metric].max()),
                }
            )
    return pd.DataFrame(rows)


def residual_spill(inputs: ChiraInputs, config: ChiraConfig) -> pd.DataFrame:
    """Return where the central plant's unpumped curtailment falls against the floor.

    Headline scenario, first shape, central plant, perfect foresight. Thermal output
    above the floor is measured on the observed hour against the seasonal floor, before
    any relaxation; see :func:`gcstorage.chira_metrics.spill_by_floor_gap`.
    """
    conditions = inputs.conditions[config.shapes[0]]
    limits = headline_limits(conditions, config)
    plant = central_plant(config)
    dispatch = PerfectForesightPolicy().dispatch(limits, plant)
    check_dispatch(dispatch, limits, plant)
    gap = conditions["thermal"] - conditions["thermal_floor"]
    return spill_by_floor_gap(dispatch, limits, plant, gap)


def run_chira(config: ChiraConfig) -> pd.DataFrame:
    """Run the whole grid; write ``runs.csv``, ``headline_summary.csv``,
    ``residual_spill_by_floor_gap.csv`` and ``run.json``."""
    inputs = load_chira_inputs(config)
    keys = run_keys(config)
    frames = []
    for number, key in enumerate(keys, start=1):
        logger.info("run %d/%d: %s", number, len(keys), key)
        frames.append(run_one(key, inputs, config))
    runs = pd.concat(frames, ignore_index=True)
    out = config.output_dir
    out.mkdir(parents=True, exist_ok=True)
    runs.to_csv(out / "runs.csv", index=False, float_format="%.4f")
    summary = headline_summary(runs, config)
    summary.to_csv(out / "headline_summary.csv", index=False, float_format="%.4f")
    residual_spill(inputs, config).to_csv(out / RESIDUAL_SPILL_FILE, float_format="%.4f")
    write_run_metadata(out, config, randomness=NO_SAMPLING)
    return summary
