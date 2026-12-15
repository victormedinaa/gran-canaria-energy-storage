"""Composition root of the desalination rescheduling scenario study.

Scenario study: no plant's hourly load, spare capacity or tank volume is public, so every
fleet parameter is swept. The inputs are those of the Salto de Chira counterfactual
(:mod:`gcstorage.chira`): the same calibrated curtailment shapes, the same thermal room
above the floor under the headline rule, the same CO2 factors and the same naive
forecaster.
"""

import itertools
import logging
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Final

import numpy as np
import pandas as pd

from gcstorage.chira import (
    ChiraInputs,
    build_policy,
    central_plant,
    headline_limits,
    load_chira_inputs,
    naive_forecaster,
)
from gcstorage.chira import valuations as chira_valuations
from gcstorage.chira_metrics import MWH_PER_GWH, TOTAL_LABEL
from gcstorage.combined import (
    ORDERS,
    Pair,
    joint,
    lexicographic_shift_first,
    lexicographic_storage_first,
    pair_totals,
    shift_first,
    storage_first,
)
from gcstorage.config import ChiraConfig, DesalinationConfig, load_chira_config
from gcstorage.fleet import (
    LAST_WEEKDAY,
    LOCAL_ZONE,
    BaselineProfile,
    FleetSchedule,
    FleetSpec,
    SweptFleet,
    tariff_peak_hours,
)
from gcstorage.forecast import Forecaster
from gcstorage.load_shift import (
    GreedyShift,
    PerfectForesightShift,
    RollingShift,
    ShiftPolicy,
    check_shift,
)
from gcstorage.load_shift_metrics import FLOW_COLUMNS, shift_metrics
from gcstorage.official import MONTH_LABEL
from gcstorage.policies import StoragePolicy
from gcstorage.provenance import NO_SAMPLING, write_run_metadata
from gcstorage.storage import Dispatch, DispatchLimits, StorageSpec, check_dispatch

logger = logging.getLogger(__name__)

SCENARIO_LABEL: Final = "Scenario study: desalination load rescheduled within each day"
METRICS: Final = (*FLOW_COLUMNS, "co2_avoided_pro_rata_t", "co2_avoided_most_emitting_first_t")
HOURS_PER_YEAR: Final = 8760
COMBINED_FILE: Final = "combined.csv"
SPARE_SWEEP_FILE: Final = "spare_sweep.csv"
COMBINED_METADATA: Final = "combined_run.json"
SWEEP_METRICS: Final = ("absorbed_gwh", "displaced_gwh", "spilled_above_spare_gwh")
SUMMARY_GROUP: Final = ("fleet", "baseline", "policy")
NIGHT_HOURS: Final = range(8)
MIDDAY_HOURS: Final = range(10, 15)
BANDS: Final = ("shape", "start", "grid")


@dataclass(frozen=True)
class ShiftKey:
    """One point of the desalination grid."""

    fleet: str
    baseline: str
    shape: str
    policy: str
    specific_energy_kwh_m3: float
    spare_fraction: float
    tank_hours: float
    tank_start_fraction: float


@dataclass(frozen=True)
class DesalinationInputs:
    """Shared inputs: Chira's inputs, the headline limits per shape and both policy sets."""

    chira: ChiraInputs
    limits: Mapping[str, DispatchLimits]
    policies: Mapping[str, ShiftPolicy]
    storage_policies: Mapping[str, StoragePolicy]


def build_shift_policies(forecaster: Forecaster) -> dict[str, ShiftPolicy]:
    """Return one instance per policy name; the rolling one caches forecasts per limits."""
    return {
        "greedy": GreedyShift(),
        "rolling": RollingShift(forecaster),
        "perfect": PerfectForesightShift(),
    }


def fleet_spec(key: ShiftKey, config: DesalinationConfig) -> FleetSpec:
    """Return the swept fleet of ``key``."""
    volume = next(fleet.daily_volume_m3 for fleet in config.fleets if fleet.name == key.fleet)
    return FleetSpec(
        daily_volume_m3=volume,
        specific_energy_kwh_m3=key.specific_energy_kwh_m3,
        spare_fraction=key.spare_fraction,
        tank_hours=key.tank_hours,
        baseline=BaselineProfile(key.baseline),
        tariff_peak_ratio=config.tariff_peak_ratio,
        tank_start_fraction=key.tank_start_fraction,
    )


def run_keys(config: DesalinationConfig, shapes: tuple[str, ...]) -> list[ShiftKey]:
    """Return the sweep block, then the band and tank-start points not already in it."""
    start = config.central_tank_start_fraction
    sweep = [
        ShiftKey(
            fleet.name,
            baseline,
            shapes[0],
            policy,
            config.central_specific_energy_kwh_m3,
            spare,
            tank,
            start,
        )
        for fleet in config.fleets
        for baseline in config.baselines
        for policy in config.policies
        for spare in config.spare_fraction
        for tank in config.tank_hours
    ]
    band = [
        ShiftKey(
            fleet.name,
            baseline,
            shape,
            policy,
            energy,
            config.central_spare_fraction,
            config.central_tank_hours,
            start,
        )
        for fleet in config.fleets
        for baseline in config.baselines
        for policy in config.policies
        for shape in shapes
        for energy in config.specific_energy_kwh_m3
    ]
    starts = [
        ShiftKey(fleet.name, baseline, shape, policy, *central_fleet_values(config)[:3], level)
        for fleet in config.fleets
        for baseline in config.baselines
        for policy in config.policies
        for shape in shapes
        for level in config.tank_start_fraction
    ]
    return list(dict.fromkeys(sweep + band + starts))


def load_desalination_inputs(chira: ChiraConfig) -> DesalinationInputs:
    """Read Chira's inputs and build the headline limits per shape once."""
    inputs = load_chira_inputs(chira)
    limits = {shape: headline_limits(frame, chira) for shape, frame in inputs.conditions.items()}
    storage_policies: dict[str, StoragePolicy] = {
        name: build_policy(name, chira.forecast) for name in chira.policies
    }
    return DesalinationInputs(
        inputs,
        limits,
        build_shift_policies(naive_forecaster(chira.forecast)),
        storage_policies,
    )


def run_one(key: ShiftKey, inputs: DesalinationInputs, config: DesalinationConfig) -> pd.DataFrame:
    """Reschedule one grid point and return its monthly and total metrics with key columns."""
    limits = inputs.limits[key.shape]
    fleet = SweptFleet(fleet_spec(key, config)).schedule(limits.index)
    shift = inputs.policies[key.policy].dispatch(limits, fleet)
    check_shift(shift, fleet)
    metrics = shift_metrics(shift, limits, fleet, chira_valuations(inputs.chira))
    for name, value in reversed(asdict(key).items()):
        metrics.insert(0, name, value)
    return metrics.reset_index(names=MONTH_LABEL)


def is_central(totals: pd.DataFrame, config: DesalinationConfig) -> pd.Series:
    """Return which total rows sit at central spare fraction and tank size."""
    return (totals["spare_fraction"] == config.central_spare_fraction) & (
        totals["tank_hours"] == config.central_tank_hours
    )


def headline_summary(
    runs: pd.DataFrame, config: DesalinationConfig, shapes: tuple[str, ...]
) -> pd.DataFrame:
    """Return per fleet, baseline, policy and metric the central value and its bands.

    All at central spare fraction and tank. ``central`` is the first shape at central
    specific energy and tank start; ``shape_min``/``shape_max`` span the shapes and
    ``start_min``/``start_max`` the tank starts, each with the rest central;
    ``grid_min``/``grid_max`` span every run: shapes times specific energies and shapes
    times tank starts.
    """
    totals = runs[runs[MONTH_LABEL] == TOTAL_LABEL]
    rows = []
    for labels, group in totals[is_central(totals, config)].groupby(
        list(SUMMARY_GROUP), sort=False
    ):
        slices = _band_slices(group, config, shapes[0])
        for metric in METRICS:
            row = {**dict(zip(SUMMARY_GROUP, labels, strict=True)), "metric": metric}
            row["central"] = float(slices["central"][metric].iloc[0])
            for band in BANDS:
                row[f"{band}_min"] = float(slices[band][metric].min())
                row[f"{band}_max"] = float(slices[band][metric].max())
            rows.append(row)
    return pd.DataFrame(rows)


def _band_slices(
    group: pd.DataFrame, config: DesalinationConfig, central_shape: str
) -> dict[str, pd.DataFrame]:
    """Return the central row and the runs each band spans, within one summary group."""
    energy = group["specific_energy_kwh_m3"] == config.central_specific_energy_kwh_m3
    start = group["tank_start_fraction"] == config.central_tank_start_fraction
    shape = group["shape"] == central_shape
    return {
        "central": group[energy & start & shape],
        "shape": group[energy & start],
        "start": group[energy & shape],
        "grid": group,
    }


def spare_sweep(
    runs: pd.DataFrame, config: DesalinationConfig, shapes: tuple[str, ...]
) -> pd.DataFrame:
    """Return the total rows of the sweep block with each value's share of its maximum.

    ``share_of_max_spare`` is the displaced energy over that at the largest swept spare
    fraction for the same fleet, baseline, policy and tank.
    """
    totals = runs[
        (runs[MONTH_LABEL] == TOTAL_LABEL)
        & (runs["shape"] == shapes[0])
        & (runs["specific_energy_kwh_m3"] == config.central_specific_energy_kwh_m3)
        & (runs["tank_start_fraction"] == config.central_tank_start_fraction)
    ]
    columns = ["fleet", "baseline", "policy", "tank_hours", "spare_fraction", *SWEEP_METRICS]
    sweep = totals[columns].sort_values(columns[:5]).reset_index(drop=True)
    group = sweep.groupby(["fleet", "baseline", "policy", "tank_hours"])["displaced_gwh"]
    top = group.transform("last")
    sweep["share_of_max_spare"] = (sweep["displaced_gwh"] / top).where(top > 0, 0.0)
    return sweep


def fleet_table(config: DesalinationConfig) -> pd.DataFrame:
    """Return each fleet's electrical size per specific energy at central spare and tank.

    Columns: annual energy (GWh/yr over 365 days), mean load, power limit and spare power
    (MW), and tank (MWh of production).
    """
    rows = []
    for fleet, energy in itertools.product(config.fleets, config.specific_energy_kwh_m3):
        key = ShiftKey(fleet.name, "flat", "", "", energy, *central_fleet_values(config)[1:])
        spec = fleet_spec(key, config)
        rows.append(
            {
                "fleet": fleet.name,
                "daily_volume_m3": spec.daily_volume_m3,
                "specific_energy_kwh_m3": energy,
                "annual_energy_gwh": spec.mean_mw * HOURS_PER_YEAR / MWH_PER_GWH,
                "mean_mw": spec.mean_mw,
                "max_mw": spec.max_mw,
                "spare_mw": spec.max_mw - spec.mean_mw,
                "tank_mwh": spec.tank_hours * spec.mean_mw,
            }
        )
    return pd.DataFrame(rows)


def curtailment_by_local_hour(limits: Mapping[str, DispatchLimits]) -> pd.DataFrame:
    """Return per shape the curtailment by Canary local hour and the tariff-peak share.

    Rows are local hours 0 to 23 with mean curtailment in MW, then shares of curtailed
    energy: ``peak_share`` in weekday tariff-peak hours (see
    :func:`gcstorage.fleet.tariff_peak_hours`), ``night_share`` from 00:00 to 08:00
    local time on all days, ``midday_share`` from 10:00 to 15:00 on all days and
    ``weekday_midday_share`` from 10:00 to 15:00 on weekdays; last ``peak_hours_share``,
    the share of hours that are tariff-peak. This is the observed side of the tariff
    inference.
    """
    columns = {}
    for shape, shape_limits in limits.items():
        curtailment = shape_limits.absorbable_mw.clip(lower=0.0)
        local_hour = np.asarray(shape_limits.index.tz_convert(LOCAL_ZONE).hour)
        peak = tariff_peak_hours(shape_limits.index)
        midday = np.isin(local_hour, list(MIDDAY_HOURS))
        masks = {
            "peak_share": peak,
            "night_share": np.isin(local_hour, list(NIGHT_HOURS)),
            "midday_share": midday,
            "weekday_midday_share": midday & _weekdays(shape_limits.index),
        }
        shares = {name: curtailment[mask].sum() / curtailment.sum() for name, mask in masks.items()}
        extra = pd.Series({**shares, "peak_hours_share": peak.mean()})
        by_hour = curtailment.groupby(local_hour).mean()
        columns[shape] = pd.concat([by_hour.rename(index=str), extra])
    return pd.DataFrame(columns).rename_axis("local_hour")


def _weekdays(index: pd.DatetimeIndex) -> np.ndarray:
    return np.asarray(index.tz_convert(LOCAL_ZONE).day_of_week) <= LAST_WEEKDAY


def run_desalination(config: DesalinationConfig) -> pd.DataFrame:
    """Run the grid; write ``runs.csv``, ``headline_summary.csv``, ``spare_sweep.csv``
    and ``fleets.csv`` and ``curtailment_by_local_hour.csv``."""
    chira = load_chira_config(config.chira_config)
    inputs = load_desalination_inputs(chira)
    keys = run_keys(config, chira.shapes)
    frames = []
    for number, key in enumerate(keys, start=1):
        logger.info("run %d/%d: %s", number, len(keys), key)
        frames.append(run_one(key, inputs, config))
    runs = pd.concat(frames, ignore_index=True)
    out = config.output_dir
    out.mkdir(parents=True, exist_ok=True)
    runs.to_csv(out / "runs.csv", index=False, float_format="%.4f")
    summary = headline_summary(runs, config, chira.shapes)
    summary.to_csv(out / "headline_summary.csv", index=False, float_format="%.4f")
    spare_sweep(runs, config, chira.shapes).to_csv(
        out / SPARE_SWEEP_FILE, index=False, float_format="%.4f"
    )
    fleet_table(config).to_csv(out / "fleets.csv", index=False, float_format="%.4f")
    curtailment_by_local_hour(inputs.limits).to_csv(
        out / "curtailment_by_local_hour.csv", float_format="%.4f"
    )
    write_run_metadata(out, config, randomness=NO_SAMPLING)
    return summary


def combined_scenario(
    config: DesalinationConfig, chira: ChiraConfig, inputs: DesalinationInputs
) -> pd.DataFrame:
    """Return the Chira and desalination pairs at central fleet values, per order.

    Runs every combined fleet, baseline, shape and policy; ``joint`` only with perfect
    foresight. The plant is at central storage and efficiency.
    """
    plant = central_plant(chira)
    co2 = chira_valuations(inputs.chira)["pro_rata"]
    storage_runs: dict[tuple[int, str], Dispatch] = {}
    rows = []
    for fleet_name, baseline, shape in itertools.product(
        config.combined_fleets, config.baselines, chira.shapes
    ):
        limits = inputs.limits[shape]
        key = ShiftKey(fleet_name, baseline, shape, "", *central_fleet_values(config))
        fleet = SweptFleet(fleet_spec(key, config)).schedule(limits.index)
        for policy in config.policies:
            pairs = _order_pairs(policy, limits, (plant, fleet), inputs, storage_runs)
            for order, pair in pairs.items():
                logger.info("combined %s %s %s %s %s", fleet_name, baseline, shape, policy, order)
                labels = {**asdict(key), "policy": policy, "order": order}
                rows.append({**labels, **pair_totals(pair, plant, co2)})
    return pd.DataFrame(rows)


def _order_pairs(
    policy: str,
    limits: DispatchLimits,
    assets: tuple[StorageSpec, FleetSchedule],
    inputs: DesalinationInputs,
    storage_runs: dict[tuple[int, str], Dispatch],
) -> dict[str, Pair]:
    """Return the pairs of one policy family: lexicographic orders and joint for perfect
    foresight, plain sequential orders otherwise. Plant runs are kept per limits."""
    if policy == "perfect":
        return {
            ORDERS[0]: lexicographic_storage_first(limits, assets),
            ORDERS[1]: lexicographic_shift_first(limits, assets),
            ORDERS[2]: joint(limits, assets),
        }
    plant, fleet = assets
    storage_policy = inputs.storage_policies[policy]
    dispatch = storage_runs.get((id(limits), policy))
    if dispatch is None:
        dispatch = storage_policy.dispatch(limits, plant)
        check_dispatch(dispatch, limits, plant)
        storage_runs[(id(limits), policy)] = dispatch
    shift_policy = inputs.policies[policy]
    return {
        ORDERS[0]: storage_first(limits, dispatch, fleet, shift_policy),
        ORDERS[1]: shift_first(limits, assets, (storage_policy, shift_policy)),
    }


def central_fleet_values(config: DesalinationConfig) -> tuple[float, float, float, float]:
    """Return central specific energy, spare fraction, tank hours and tank start."""
    return (
        config.central_specific_energy_kwh_m3,
        config.central_spare_fraction,
        config.central_tank_hours,
        config.central_tank_start_fraction,
    )


def run_combined(config: DesalinationConfig) -> pd.DataFrame:
    """Run :func:`combined_scenario` and write ``combined.csv`` with its metadata."""
    chira = load_chira_config(config.chira_config)
    table = combined_scenario(config, chira, load_desalination_inputs(chira))
    out = config.output_dir
    out.mkdir(parents=True, exist_ok=True)
    table.to_csv(out / COMBINED_FILE, index=False, float_format="%.4f")
    write_run_metadata(out, config, COMBINED_METADATA, NO_SAMPLING)
    return table


def central_shifts(conditions: pd.DataFrame, config: DesalinationConfig) -> pd.DataFrame:
    """Return each fleet and policy's totals at central values on ``conditions``, no CO2.

    Uses the headline rule of the Chira config; the smoke command runs it on the sample
    week, which has no emission data.
    """
    chira = load_chira_config(config.chira_config)
    limits = headline_limits(conditions, chira)
    policies = build_shift_policies(naive_forecaster(chira.forecast))
    rows = {}
    for fleet_name, policy in itertools.product(
        (fleet.name for fleet in config.fleets), config.policies
    ):
        key = ShiftKey(fleet_name, "flat", "", policy, *central_fleet_values(config))
        fleet = SweptFleet(fleet_spec(key, config)).schedule(limits.index)
        shift = policies[policy].dispatch(limits, fleet)
        check_shift(shift, fleet)
        totals = shift_metrics(shift, limits, fleet, {}).loc[TOTAL_LABEL]
        rows[(fleet_name, policy)] = totals[["absorbed_gwh", "displaced_gwh", "shifted_gwh"]]
    return pd.DataFrame(rows).T.rename_axis(["fleet", "policy"])
