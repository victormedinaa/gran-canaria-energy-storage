"""Composition root: builds sources from a config and runs the curtailment estimate."""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Final

import pandas as pd

from gcstorage.cache import RawCache
from gcstorage.calibration import MonthlyCalibratedCurtailment, renewable_headroom
from gcstorage.capacity import (
    CapacitySource,
    ObservedFloorCapacity,
    ObservedPeakCapacity,
    TabulatedCapacity,
)
from gcstorage.conditions import hourly_conditions
from gcstorage.config import CapacityConfig, DataConfig, RunConfig, SiteConfig
from gcstorage.crosscheck import compare_sources
from gcstorage.curtailment import (
    CurtailmentSource,
    EstimatedCurtailment,
    EstimationInputs,
    estimate_curtailment,
    thermal_floor,
)
from gcstorage.download import day_range
from gcstorage.errors import MissingCacheError
from gcstorage.figures import plot_curtailment_window, plot_official_comparison
from gcstorage.hourly import deduplicate, local_dates, to_hourly
from gcstorage.official import OfficialCurtailmentArchive
from gcstorage.official_comparison import (
    annual_comparison,
    capacity_by_month,
    capacity_plausibility,
    monthly_comparison,
    rank_correlations,
    security_rule_diagnostics,
)
from gcstorage.provenance import write_hourly_csv, write_run_metadata
from gcstorage.shapes import (
    MAX_SHAPE_FACTOR,
    SHAPE_NAMES,
    ShapeInputs,
    build_shape,
    calibrate_shape,
    guard_sensitivity,
    shape_summary,
)
from gcstorage.sources import (
    CachedSource,
    GenerationSource,
    SourceName,
    build_generation_source,
    build_source,
)
from gcstorage.summary import compare_with_reference, period_totals
from gcstorage.weather import SHORTWAVE, WIND_SPEED, Era5Archive, Site

logger = logging.getLogger(__name__)

SENSITIVITY_GUARDS: Final = (5.0, MAX_SHAPE_FACTOR, 20.0, float("inf"))


@dataclass(frozen=True)
class CurtailmentRun:
    """Everything a curtailment run produced; ``source`` is the configured input."""

    inputs: EstimationInputs
    estimate: EstimatedCurtailment
    source: CurtailmentSource
    annual: pd.DataFrame
    monthly: pd.DataFrame
    comparison: pd.DataFrame | None


def load_hourly(source: GenerationSource, days: Sequence[date]) -> pd.DataFrame:
    """Read ``days`` from ``source``, remove overlaps and average to UTC hours.

    Only samples whose local Atlantic/Canary date is one of ``days`` are kept, so every
    returned hour belongs to a requested day.
    """
    merged = deduplicate({day: source.observations(day) for day in days})
    wanted = pd.Series(local_dates(merged.index)).isin(set(days)).to_numpy()
    kept = merged.loc[wanted]
    return to_hourly(kept).dropna(how="all")


def weather_window(start: date, end: date) -> tuple[date, date]:
    """Return the UTC date range that covers local days ``start`` to ``end``."""
    return start - timedelta(days=1), end


def source_routes(data: DataConfig) -> list[tuple[SourceName, date]]:
    """Return the configured ``(name, start)`` source routes."""
    return [(route.name, route.start) for route in data.sources]


def to_sites(configs: Sequence[SiteConfig]) -> list[Site]:
    """Convert site configs into domain values."""
    return [Site(c.name, c.latitude, c.longitude) for c in configs]


def load_weather(data: DataConfig, archive: Era5Archive) -> pd.DataFrame:
    """Return wind speed averaged over wind sites and radiation over PV sites."""
    first, last = weather_window(data.start, data.end)
    wind = archive.hourly(to_sites(data.wind_sites), first, last)[WIND_SPEED]
    solar = archive.hourly(to_sites(data.pv_sites), first, last)[SHORTWAVE]
    return pd.DataFrame({WIND_SPEED: wind, SHORTWAVE: solar})


def build_capacity(config: CapacityConfig) -> CapacitySource:
    """Return the capacity variant named in the config."""
    table = capacity_table(config)
    if table is None:
        return ObservedPeakCapacity(config.window_days, config.quantile)
    if config.kind == "tabulated_observed_floor":
        return ObservedFloorCapacity(table)
    return table


def capacity_table(config: CapacityConfig) -> TabulatedCapacity | None:
    """Return the cited capacity table, or ``None`` for the observed-peak variant."""
    if config.kind == "observed_peak":
        return None
    return TabulatedCapacity(tuple(point.to_point() for point in config.points))


def days_of(data: DataConfig) -> list[date]:
    """Return every ``data.stride``-th local day from ``data.start`` to ``data.end``."""
    return day_range(data.start, data.end, data.stride)


def run_curtailment(config: RunConfig) -> CurtailmentRun:
    """Estimate curtailment for the configured window and write every output file."""
    cache = RawCache(config.data.cache_dir)
    source = build_generation_source(source_routes(config.data), config.data.cache_dir)
    observed = load_hourly(source, days_of(config.data))
    weather = load_weather(config.data, Era5Archive(cache))
    capacity = build_capacity(config.capacity).hourly(observed.dropna())
    inputs = EstimationInputs.aligned(observed, weather, capacity)
    estimate = estimate_curtailment(inputs, config.curtailment)
    curtailment = select_curtailment_input(config, estimate, inputs)
    annual = period_totals(estimate.estimate, inputs.observed, "year")
    monthly = period_totals(estimate.estimate, inputs.observed, "month")
    comparison = None
    if config.reference is not None and config.reference.year in annual.index:
        comparison = compare_with_reference(annual, config.reference)
    run = CurtailmentRun(inputs, estimate, curtailment, annual, monthly, comparison)
    write_outputs(run, config)
    return run


def select_curtailment_input(
    config: RunConfig, estimate: EstimatedCurtailment, inputs: EstimationInputs
) -> CurtailmentSource:
    """Return the curtailment source named by ``config.curtailment_input``.

    Raises
    ------
    MissingCacheError
        If the calibrated input is chosen and official data is not cached.
    """
    if config.curtailment_input == "raw_estimate":
        return estimate
    shape = build_shape(config.calibration_shape, config.curtailment.central_margin_mw)
    shaped = shape_inputs(config, estimate, inputs, load_official(config))
    return calibrate_shape(shape, shaped, renewable_headroom(inputs))


def shape_inputs(
    config: RunConfig,
    estimate: EstimatedCurtailment,
    inputs: EstimationInputs,
    official: pd.DataFrame,
) -> ShapeInputs:
    """Collect what the hourly shapes need from one run."""
    settings = config.curtailment
    floor = thermal_floor(inputs.thermal, settings.floor_quantile, settings.floor_period)
    return ShapeInputs(estimate.estimate, official["total_mwh"], inputs.observed, floor)


def write_outputs(run: CurtailmentRun, config: RunConfig) -> None:
    """Write tables, the hourly band and ``run.json`` into ``config.output_dir``."""
    out = config.output_dir
    out.mkdir(parents=True, exist_ok=True)
    conditions = hourly_conditions(
        run.inputs.observed,
        run.source,
        config.curtailment.floor_quantile,
        config.curtailment.floor_period,
    )
    write_hourly_csv(conditions.to_frame(), out / "curtailment_hourly.csv.gz")
    write_hourly_csv(run.estimate.estimate.to_frame(), out / "raw_estimate_hourly.csv.gz")
    run.annual.to_csv(out / "curtailment_annual.csv", float_format="%.4f")
    run.monthly.to_csv(out / "curtailment_monthly.csv", float_format="%.4f")
    run.estimate.diagnostics.to_csv(out / "fit_diagnostics.csv", float_format="%.4f")
    if run.comparison is not None:
        run.comparison.to_csv(out / "comparison_published.csv", index=False, float_format="%.4f")
    write_run_metadata(out, config)
    logger.info("wrote outputs to %s", out)


def write_window_figure(run: CurtailmentRun, config: RunConfig, path: Path) -> Path:
    """Plot the whole run window; intended for short windows such as the smoke week."""
    floor = thermal_floor(
        run.inputs.thermal, config.curtailment.floor_quantile, config.curtailment.floor_period
    )
    threshold = floor + config.curtailment.central_margin_mw
    title = (
        f"Estimated curtailment, {config.data.start} to {config.data.end} "
        f"(model fitted on this window only)"
    )
    return plot_curtailment_window(run.inputs, run.estimate.estimate, threshold, path, title)


@dataclass(frozen=True)
class OfficialComparison:
    """Everything the comparison with official monthly curtailment produced."""

    monthly: pd.DataFrame
    annual: pd.DataFrame
    calibration: MonthlyCalibratedCurtailment
    shapes: Mapping[str, MonthlyCalibratedCurtailment]
    guard_sensitivity: pd.DataFrame
    diagnostics: pd.DataFrame
    correlations: pd.Series
    plausibility: pd.DataFrame
    capacity: pd.DataFrame


def load_official(config: RunConfig) -> pd.DataFrame:
    """Return cached official monthly curtailment for every year of the config window."""
    archive = OfficialCurtailmentArchive(RawCache(config.data.cache_dir))
    years = range(config.data.start.year, config.data.end.year + 1)
    return pd.concat([archive.monthly(year) for year in years])


def run_official_comparison(
    config: RunConfig, output_dir: Path, figure: Path
) -> OfficialComparison:
    """Estimate, compare with e·sios monthly curtailment, calibrate under caps and write.

    Every shape in ``SHAPE_NAMES`` is calibrated; the configured one drives the comparison
    tables. The central shape's guard is also run at ``SENSITIVITY_GUARDS``.
    """
    run = run_curtailment(config)
    official = load_official(config)
    raw = run.estimate.estimate
    headroom = renewable_headroom(run.inputs)
    shaped = shape_inputs(config, run.estimate, run.inputs, official)
    margin = config.curtailment.central_margin_mw
    shapes: dict[str, MonthlyCalibratedCurtailment] = {
        name: calibrate_shape(build_shape(name, margin), shaped, headroom) for name in SHAPE_NAMES
    }
    calibration = shapes[config.calibration_shape]
    monthly = monthly_comparison(raw, calibration, run.inputs.observed, official)
    diagnostics = security_rule_diagnostics(run.inputs, config.curtailment, official)
    result = OfficialComparison(
        monthly,
        annual_comparison(monthly, config.reference),
        calibration,
        shapes,
        guard_sensitivity(shaped, headroom, SENSITIVITY_GUARDS),
        diagnostics,
        rank_correlations(diagnostics),
        capacity_plausibility(run.inputs, calibration.calibrated),
        _capacity_by_month(run, config),
    )
    _write_comparison(result, run, config, output_dir, official.loc[monthly.index])
    plot_official_comparison(monthly, diagnostics, figure)
    return result


def _capacity_by_month(run: CurtailmentRun, config: RunConfig) -> pd.DataFrame:
    table = capacity_table(config.capacity)
    observed = run.inputs.observed
    hourly_table = table.hourly(observed) if table is not None else None
    return capacity_by_month(observed, run.inputs.capacity, hourly_table)


def _write_comparison(
    result: OfficialComparison,
    run: CurtailmentRun,
    config: RunConfig,
    out: Path,
    official: pd.DataFrame,
) -> None:
    out.mkdir(parents=True, exist_ok=True)
    official.to_csv(out / "official_monthly_mwh.csv", float_format="%.2f")
    result.monthly.to_csv(out / "monthly_comparison.csv", float_format="%.4f")
    result.annual.to_csv(out / "annual_comparison.csv", index=False, float_format="%.4f")
    result.calibration.factors.to_csv(out / "calibration_factors.csv", float_format="%.4f")
    result.guard_sensitivity.to_csv(out / "guard_sensitivity.csv", float_format="%.4f")
    result.diagnostics.to_csv(out / "security_rule_diagnostics.csv", float_format="%.4f")
    result.plausibility.to_csv(out / "calibration_plausibility.csv", float_format="%.4f")
    result.correlations.rename("spearman_with_official").to_csv(
        out / "security_rule_correlations.csv", float_format="%.4f"
    )
    shape_summary(result.shapes).to_csv(out / "shape_summary.csv", float_format="%.4f")
    result.capacity.to_csv(out / "capacity_monthly.csv", float_format="%.4f")
    for name, calibration in result.shapes.items():
        conditions = hourly_conditions(
            run.inputs.observed,
            calibration,
            config.curtailment.floor_quantile,
            config.curtailment.floor_period,
        )
        file_name = calibrated_hourly_file(name, config.calibration_shape)
        write_hourly_csv(conditions.to_frame(), out / file_name)
    write_run_metadata(out, config)


def calibrated_hourly_file(shape: str, configured: str) -> str:
    """Return the file name of a shape's calibrated hourly conditions.

    The configured shape keeps the plain name ``calibrated_hourly.csv.gz``.
    """
    return (
        "calibrated_hourly.csv.gz" if shape == configured else f"calibrated_hourly_{shape}.csv.gz"
    )


def load_native(source: CachedSource, days: Sequence[date]) -> pd.DataFrame:
    """Return native-step observations of the cached ``days``, overlaps removed."""
    cached = [day for day in days if source.is_cached(day)]
    if not cached:
        raise MissingCacheError("none of the requested days is cached for this source")
    merged = deduplicate({day: source.observations(day) for day in cached})
    wanted = pd.Series(local_dates(merged.index)).isin(set(cached)).to_numpy()
    return merged.loc[wanted]


def run_crosscheck(cache_dir: Path, days: Sequence[date]) -> pd.DataFrame:
    """Compare e·sios with the public endpoint on the ``days`` both have cached."""
    cache = RawCache(cache_dir)
    public = build_source("visiona", cache, None)
    esios = build_source("esios", cache, None)
    shared = [day for day in days if public.is_cached(day) and esios.is_cached(day)]
    table = compare_sources(load_native(public, shared), load_native(esios, shared))
    table.insert(0, "days", len(shared))
    return table
