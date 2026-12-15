"""Composition root: builds sources from a config and runs the curtailment estimate."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from gcstorage.cache import RawCache
from gcstorage.capacity import CapacitySource, ObservedPeakCapacity, TabulatedCapacity
from gcstorage.conditions import hourly_conditions
from gcstorage.config import CapacityConfig, DataConfig, RunConfig, SiteConfig
from gcstorage.curtailment import (
    EstimatedCurtailment,
    EstimationInputs,
    estimate_curtailment,
    thermal_floor,
)
from gcstorage.download import day_range
from gcstorage.figures import plot_curtailment_window
from gcstorage.hourly import deduplicate, local_dates, to_hourly
from gcstorage.provenance import write_run_metadata
from gcstorage.sources import GenerationSource, SourceName, build_generation_source
from gcstorage.summary import compare_with_reference, period_totals
from gcstorage.weather import SHORTWAVE, WIND_SPEED, Era5Archive, Site

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CurtailmentRun:
    """Everything a curtailment run produced."""

    inputs: EstimationInputs
    estimate: EstimatedCurtailment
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
    if config.kind == "tabulated":
        return TabulatedCapacity(tuple(point.to_point() for point in config.points))
    return ObservedPeakCapacity(config.window_days, config.quantile)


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
    annual = period_totals(estimate.estimate, inputs.observed, "year")
    monthly = period_totals(estimate.estimate, inputs.observed, "month")
    comparison = None
    if config.reference is not None and config.reference.year in annual.index:
        comparison = compare_with_reference(annual, config.reference)
    run = CurtailmentRun(inputs, estimate, annual, monthly, comparison)
    write_outputs(run, config)
    return run


def write_outputs(run: CurtailmentRun, config: RunConfig) -> None:
    """Write tables, the hourly band and ``run.json`` into ``config.output_dir``."""
    out = config.output_dir
    out.mkdir(parents=True, exist_ok=True)
    conditions = hourly_conditions(
        run.inputs.observed, run.estimate, config.curtailment.floor_quantile
    )
    conditions.to_frame().to_csv(out / "curtailment_hourly.csv.gz", float_format="%.3f")
    run.annual.to_csv(out / "curtailment_annual.csv", float_format="%.4f")
    run.monthly.to_csv(out / "curtailment_monthly.csv", float_format="%.4f")
    run.estimate.diagnostics.to_csv(out / "fit_diagnostics.csv", float_format="%.4f")
    if run.comparison is not None:
        run.comparison.to_csv(out / "comparison_published.csv", index=False, float_format="%.4f")
    write_run_metadata(out, config)
    logger.info("wrote outputs to %s", out)


def write_window_figure(run: CurtailmentRun, config: RunConfig, path: Path) -> Path:
    """Plot the whole run window; intended for short windows such as the smoke week."""
    floor = thermal_floor(run.inputs.thermal, config.curtailment.floor_quantile)
    threshold = floor + config.curtailment.central_margin_mw
    title = (
        f"Estimated curtailment, {config.data.start} to {config.data.end} "
        f"(model fitted on this window only)"
    )
    return plot_curtailment_window(run.inputs, run.estimate.estimate, threshold, path, title)
