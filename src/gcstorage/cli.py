"""Command-line interface ``gcstorage``."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv

from gcstorage.cache import RawCache
from gcstorage.chira import central_policies, run_chira
from gcstorage.chira_forecast import run_forecast_diagnostic
from gcstorage.config import (
    RunConfig,
    load_chira_config,
    load_config,
    load_desalination_config,
)
from gcstorage.desalination import (
    SCENARIO_LABEL,
    SPARE_SWEEP_FILE,
    central_shifts,
    run_combined,
    run_desalination,
)
from gcstorage.download import day_range, download_days, last_good_day
from gcstorage.emissions import CanaryEmissionFactors
from gcstorage.errors import GcStorageError, NoValidCurveError
from gcstorage.esios import CO2_INDICATOR, TOKEN_VARIABLE, IndicatorDays
from gcstorage.figures import plot_spare_capacity
from gcstorage.http import RetryPolicy
from gcstorage.indicator_info import IndicatorInfo
from gcstorage.official import OfficialCurtailmentArchive, annual_totals
from gcstorage.pipeline import (
    load_hourly,
    load_official,
    run_crosscheck,
    run_curtailment,
    run_official_comparison,
    source_routes,
    to_sites,
    weather_window,
    write_window_figure,
)
from gcstorage.provenance import write_run_metadata
from gcstorage.reconcile import load_references, reconcile_year
from gcstorage.secrets import SecretToken
from gcstorage.sources import build_generation_source, build_http
from gcstorage.visiona import VisionaSource
from gcstorage.weather import Era5Archive

logger = logging.getLogger("gcstorage")

SMOKE_CONFIG = Path("configs/smoke.yaml")
HEADLINE_CONFIG = Path("configs/headline.yaml")
REFERENCE_TABLE = Path("configs/reference_annual.yaml")
SMOKE_FIGURE = Path("docs/figures/smoke_curtailment.png")
OFFICIAL_OUTPUT = Path("results/official_headline")
OFFICIAL_FIGURE = Path("docs/figures/official_vs_estimate_headline.png")
OFFICIAL_SERIES = Path("results/official_erni/monthly_mwh.csv")
CHIRA_CONFIG = Path("configs/chira.yaml")
DESALINATION_CONFIG = Path("configs/desalination.yaml")


def main(argv: Sequence[str] | None = None) -> int:
    """Parse arguments, run one subcommand and return the process exit code."""
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    load_dotenv(override=False)
    try:
        args.handler(args)
    except (GcStorageError, FileNotFoundError) as error:
        logger.error("%s", error)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser with every subcommand."""
    parser = argparse.ArgumentParser(
        prog="gcstorage",
        description="Observed Gran Canaria generation, ERA5 weather and an hourly "
        "curtailment estimate with its range.",
    )
    commands = parser.add_subparsers(required=True, metavar="COMMAND")
    _add_smoke(commands)
    _add_download(commands)
    _add_curtailment(commands)
    _add_reconcile(commands)
    _add_last_day(commands)
    _add_compare_official(commands)
    _add_official_series(commands)
    _add_indicator_info(commands)
    _add_crosscheck(commands)
    _add_chira(commands)
    _add_desalination(commands)
    return parser


def _add_compare_official(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    compare = commands.add_parser(
        "compare-official",
        help="compare the estimate with e·sios monthly curtailment and calibrate to it",
    )
    compare.add_argument("--config", type=Path, default=HEADLINE_CONFIG, help="run config")
    compare.add_argument(
        "--output-dir", type=Path, default=OFFICIAL_OUTPUT, help="directory for the tables"
    )
    compare.add_argument("--figure", type=Path, default=OFFICIAL_FIGURE, help="output figure")
    compare.set_defaults(handler=_compare_official)


def _add_chira(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    chira = commands.add_parser(
        "chira",
        help="counterfactual Salto de Chira dispatch over the calibrated curtailment",
    )
    chira.add_argument("--config", type=Path, default=CHIRA_CONFIG, help="Chira config")
    chira.set_defaults(handler=_chira)
    diagnostic = commands.add_parser(
        "chira-forecasts",
        help="rerun the central rolling plan with oracle and split forecasts, against greedy "
        "and perfect foresight",
    )
    diagnostic.add_argument("--config", type=Path, default=CHIRA_CONFIG, help="Chira config")
    diagnostic.set_defaults(handler=_chira_forecasts)


def _add_desalination(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    grid = commands.add_parser(
        "desalination",
        help="scenario study: reschedule desalination load over the calibrated curtailment, "
        "sweeping spare capacity, tank hours, specific energy and baseline; writes Figure 2",
    )
    grid.add_argument(
        "--config", type=Path, default=DESALINATION_CONFIG, help="desalination config"
    )
    grid.set_defaults(handler=_desalination)
    combined = commands.add_parser(
        "desalination-combined",
        help="pair the Chira counterfactual with desalination rescheduling in both orders "
        "and jointly, at central fleet values",
    )
    combined.add_argument(
        "--config", type=Path, default=DESALINATION_CONFIG, help="desalination config"
    )
    combined.set_defaults(handler=_desalination_combined)


def _add_official_series(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    series = commands.add_parser(
        "official-series",
        help="write cached e·sios monthly curtailment (2200 to 2202) for the config window",
    )
    series.add_argument("--config", type=Path, default=HEADLINE_CONFIG, help="run config")
    series.add_argument("--output", type=Path, default=OFFICIAL_SERIES, help="output CSV")
    series.set_defaults(handler=_official_series)


def _add_indicator_info(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    info = commands.add_parser(
        "indicator-info",
        help="print name, time step and geographies of e·sios indicators; needs ESIOS_TOKEN",
    )
    info.add_argument("indicators", type=int, nargs="+", help="e·sios indicator ids")
    info.add_argument("--start", type=date.fromisoformat, required=True, help="first UTC day")
    info.add_argument("--end", type=date.fromisoformat, required=True, help="last UTC day")
    info.add_argument("--cache-dir", type=Path, default=Path("data/cache"))
    info.set_defaults(handler=_indicator_info)


def _add_crosscheck(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    crosscheck = commands.add_parser(
        "crosscheck", help="compare e·sios with the public endpoint on days both have cached"
    )
    crosscheck.add_argument("--start", type=date.fromisoformat, default=date(2025, 1, 1))
    crosscheck.add_argument("--end", type=date.fromisoformat, default=date(2025, 12, 10))
    crosscheck.add_argument("--cache-dir", type=Path, default=Path("data/cache"))
    crosscheck.add_argument(
        "--output", type=Path, default=Path("results/crosscheck/visiona_vs_esios_2025.csv")
    )
    crosscheck.set_defaults(handler=_crosscheck)


def _add_smoke(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    smoke = commands.add_parser(
        "smoke", help="run the curtailment estimate on the committed one-week sample"
    )
    smoke.add_argument("--config", type=Path, default=SMOKE_CONFIG, help="run config (YAML)")
    smoke.add_argument("--figure", type=Path, default=SMOKE_FIGURE, help="output figure path")
    smoke.set_defaults(handler=_smoke)


def _add_download(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    download = commands.add_parser(
        "download", help="fill the local cache with observations and ERA5 weather"
    )
    download.add_argument("--config", type=Path, default=HEADLINE_CONFIG, help="run config")
    download.add_argument(
        "--start", type=date.fromisoformat, help="first local day (overrides config)"
    )
    download.add_argument(
        "--end", type=date.fromisoformat, help="last local day (overrides config)"
    )
    download.add_argument("--stride", type=int, default=1, help="download every N-th day")
    download.add_argument(
        "--only",
        choices=("all", "generation", "weather", "official", "emission-factors", "co2"),
        default="all",
        help="restrict the download to one kind of data; 'all' is generation and weather, "
        "'official' is e·sios monthly curtailment (needs ESIOS_TOKEN), 'emission-factors' "
        "REData yearly CO2 and generation by technology for the Canary system, and 'co2' "
        "e·sios 10356, Gran Canaria real-time CO2, one request per day (needs ESIOS_TOKEN)",
    )
    download.add_argument(
        "--min-interval", type=float, default=1.0, help="seconds between request starts"
    )
    download.set_defaults(handler=_download)


def _add_curtailment(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    curtailment = commands.add_parser(
        "curtailment", help="estimate hourly curtailment from the cache for a config"
    )
    curtailment.add_argument("--config", type=Path, default=HEADLINE_CONFIG, help="run config")
    curtailment.set_defaults(handler=_curtailment)


def _add_reconcile(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    reconcile = commands.add_parser(
        "reconcile", help="compare annualised cached data with published annual totals"
    )
    reconcile.add_argument("--year", type=int, required=True, help="calendar year")
    reconcile.add_argument("--stride", type=int, default=1, help="use every N-th cached day")
    reconcile.add_argument("--end", type=date.fromisoformat, help="last day if the year is partial")
    reconcile.add_argument("--config", type=Path, default=HEADLINE_CONFIG, help="run config")
    reconcile.add_argument(
        "--references", type=Path, default=REFERENCE_TABLE, help="reference table"
    )
    reconcile.add_argument("--output-dir", type=Path, default=Path("results/reconcile"))
    reconcile.set_defaults(handler=_reconcile)


def _add_last_day(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    last_day = commands.add_parser(
        "last-day", help="binary-search the last day the visiona service still serves"
    )
    last_day.add_argument("--good", type=date.fromisoformat, required=True, help="a valid day")
    last_day.add_argument("--bad", type=date.fromisoformat, required=True, help="an invalid day")
    last_day.add_argument("--cache-dir", type=Path, default=Path("data/cache"))
    last_day.set_defaults(handler=_last_day)


def _smoke(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    run = run_curtailment(config)
    figure = write_window_figure(run, config, args.figure)
    table = run.annual[
        [
            "hours",
            "observed_renewable_gwh",
            "curtailment_low_gwh",
            "curtailment_central_gwh",
            "curtailment_high_gwh",
        ]
    ]
    sys.stdout.write(
        "One-week smoke sample; curtailment model fitted on this week only, not a result.\n"
    )
    sys.stdout.write(table.to_string(float_format=lambda v: f"{v:.3f}") + "\n")
    sys.stdout.write(f"outputs: {config.output_dir}  figure: {figure}\n")
    _smoke_storage(config.output_dir)


def _smoke_storage(output_dir: Path) -> None:
    conditions = pd.read_csv(
        output_dir / "curtailment_hourly.csv.gz", index_col=0, parse_dates=True
    )
    table = central_policies(conditions, load_chira_config(CHIRA_CONFIG))
    table.to_csv(output_dir / "headline.csv", float_format="%.4f")
    sys.stdout.write(
        "Counterfactual: Salto de Chira is not operating; 3.5 GWh on the raw estimate "
        "of the smoke week, a pipeline check and not a result.\n"
    )
    sys.stdout.write(table.to_string(float_format=lambda v: f"{v:.3f}") + "\n")
    shifts = central_shifts(conditions, load_desalination_config(DESALINATION_CONFIG))
    shifts.to_csv(output_dir / "desalination.csv", float_format="%.4f")
    sys.stdout.write(f"{SCENARIO_LABEL}; central fleet values on the same week, not a result.\n")
    sys.stdout.write(shifts.to_string(float_format=lambda v: f"{v:.3f}") + "\n")


def _download(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    start = args.start or config.data.start
    end = args.end or config.data.end
    policy = RetryPolicy(min_interval_s=args.min_interval)
    if args.only in ("all", "generation"):
        source = build_generation_source(source_routes(config.data), config.data.cache_dir, policy)
        report = download_days(source, day_range(start, end, args.stride))
        logger.info(
            "generation: %d fetched, %d already cached, %d invalid, %d failed",
            len(report.fetched),
            len(report.skipped),
            len(report.invalid),
            len(report.failed),
        )
        if report.invalid:
            logger.warning("invalid days: %s", ", ".join(map(str, report.invalid[:20])))
    if args.only in ("all", "weather"):
        _download_weather(config, start, end, policy)
    if args.only == "official":
        _download_official(config, start, end, policy)
    if args.only == "emission-factors":
        _download_emission_factors(config, start, end, policy)
    if args.only == "co2":
        _download_co2(config, day_range(start, end, args.stride), policy)


def _download_co2(config: RunConfig, days: Sequence[date], policy: RetryPolicy) -> None:
    token = SecretToken.from_env(TOKEN_VARIABLE)
    source = IndicatorDays(
        CO2_INDICATOR, RawCache(config.data.cache_dir), build_http(policy, token), token
    )
    report = download_days(source, days)
    logger.info(
        "co2 (e·sios %d): %d fetched, %d already cached, %d failed",
        CO2_INDICATOR,
        len(report.fetched),
        len(report.skipped),
        len(report.failed),
    )
    if report.failed:
        logger.warning("failed days, rerun to retry: %s", ", ".join(map(str, report.failed[:20])))


def _download_official(config: RunConfig, start: date, end: date, policy: RetryPolicy) -> None:
    token = SecretToken.from_env(TOKEN_VARIABLE)
    archive = OfficialCurtailmentArchive(
        RawCache(config.data.cache_dir), build_http(policy, token), token
    )
    for year in range(start.year, end.year + 1):
        archive.fetch(year)
    logger.info("official curtailment cached for %d to %d", start.year, end.year)


def _download_emission_factors(
    config: RunConfig, start: date, end: date, policy: RetryPolicy
) -> None:
    archive = CanaryEmissionFactors(RawCache(config.data.cache_dir), build_http(policy))
    for year in range(start.year, end.year + 1):
        archive.fetch(year)
    logger.info("REData emission factors cached for %d to %d", start.year, end.year)


def _download_weather(config: RunConfig, start: date, end: date, policy: RetryPolicy) -> None:
    archive = Era5Archive(RawCache(config.data.cache_dir), build_http(policy))
    first, last = weather_window(start, end)
    for site in to_sites((*config.data.wind_sites, *config.data.pv_sites)):
        archive.fetch(site, first, last)
    logger.info("weather cached for %s to %s", first, last)


def _curtailment(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    run = run_curtailment(config)
    sys.stdout.write(run.annual.to_string(float_format=lambda v: f"{v:.3f}") + "\n")
    if run.comparison is not None:
        sys.stdout.write(run.comparison.T.to_string() + "\n")


def _reconcile(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    references = load_references(args.references)
    if args.year not in references:
        raise GcStorageError(f"no reference figures for {args.year} in {args.references}")
    last = args.end or date(args.year, 12, 31)
    source = build_generation_source(source_routes(config.data), config.data.cache_dir)
    hourly = load_hourly(source, day_range(date(args.year, 1, 1), last, args.stride))
    table = reconcile_year(hourly, references[args.year])
    args.output_dir.mkdir(parents=True, exist_ok=True)
    path = args.output_dir / f"units_{args.year}.csv"
    table.to_csv(path, index=False, float_format="%.4f")
    write_run_metadata(args.output_dir, config, f"run_{args.year}.json")
    with pd.option_context("display.width", 120):
        sys.stdout.write(table.to_string(index=False) + "\n")
    sys.stdout.write(f"written: {path}\n")


def _compare_official(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    result = run_official_comparison(config, args.output_dir, args.figure)
    with pd.option_context("display.width", 160):
        sys.stdout.write(result.annual.to_string(index=False) + "\n")
        sys.stdout.write(result.correlations.to_string() + "\n")
    sys.stdout.write(f"outputs: {args.output_dir}  figure: {args.figure}\n")


def _chira(args: argparse.Namespace) -> None:
    config = load_chira_config(args.config)
    summary = run_chira(config)
    sys.stdout.write("Counterfactual: Salto de Chira is not operating.\n")
    with pd.option_context("display.width", 160):
        sys.stdout.write(summary.to_string(index=False, float_format=lambda v: f"{v:.2f}") + "\n")
    sys.stdout.write(f"outputs: {config.output_dir}\n")


def _chira_forecasts(args: argparse.Namespace) -> None:
    config = load_chira_config(args.config)
    table = run_forecast_diagnostic(config)
    sys.stdout.write("Counterfactual: Salto de Chira is not operating.\n")
    with pd.option_context("display.width", 200):
        sys.stdout.write(table.to_string(float_format=lambda v: f"{v:.2f}") + "\n")
    sys.stdout.write(f"outputs: {config.output_dir}\n")


def _desalination(args: argparse.Namespace) -> None:
    config = load_desalination_config(args.config)
    summary = run_desalination(config)
    sweep = pd.read_csv(config.output_dir / SPARE_SWEEP_FILE)
    figure = plot_spare_capacity(sweep, config.central_spare_fraction, config.figure)
    sys.stdout.write(f"{SCENARIO_LABEL}.\n")
    central = summary.pivot_table(
        index=["fleet", "baseline", "policy"], columns="metric", values="central"
    )[["absorbed_gwh", "displaced_gwh", "co2_avoided_pro_rata_t"]]
    with pd.option_context("display.width", 160):
        sys.stdout.write(central.to_string(float_format=lambda v: f"{v:.2f}") + "\n")
    sys.stdout.write(f"outputs: {config.output_dir}  figure: {figure}\n")


def _desalination_combined(args: argparse.Namespace) -> None:
    config = load_desalination_config(args.config)
    table = run_combined(config)
    sys.stdout.write(
        "Counterfactual: Salto de Chira is not operating. Desalination: scenario study.\n"
    )
    columns = ["fleet", "baseline", "shape", "policy", "order", "combined_displaced_gwh"]
    with pd.option_context("display.width", 160):
        sys.stdout.write(table[columns].to_string(index=False, float_format="{:.2f}".format))
    sys.stdout.write(f"\noutputs: {config.output_dir}\n")


def _official_series(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    official = load_official(config)
    first, last = config.data.start.strftime("%Y-%m"), config.data.end.strftime("%Y-%m")
    window = official.loc[(official.index >= first) & (official.index <= last)]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    window.to_csv(args.output, float_format="%.2f")
    annual_path = args.output.with_name("annual_mwh.csv")
    annual = annual_totals(window)
    annual.to_csv(annual_path, float_format="%.4f")
    sys.stdout.write(window.to_string() + "\n" + annual.to_string() + "\n")
    sys.stdout.write(f"written: {args.output} and {annual_path}\n")


def _indicator_info(args: argparse.Namespace) -> None:
    token = SecretToken.from_env(TOKEN_VARIABLE)
    info = IndicatorInfo(RawCache(args.cache_dir), build_http(RetryPolicy(), token), token)
    for indicator in args.indicators:
        sys.stdout.write(info.summary(indicator, args.start, args.end).describe() + "\n")


def _crosscheck(args: argparse.Namespace) -> None:
    table = run_crosscheck(args.cache_dir, day_range(args.start, args.end))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(args.output, float_format="%.4f")
    with pd.option_context("display.width", 160):
        sys.stdout.write(table.to_string(float_format=lambda v: f"{v:.3f}") + "\n")
    sys.stdout.write(f"written: {args.output}\n")


def _last_day(args: argparse.Namespace) -> None:
    source = VisionaSource(RawCache(args.cache_dir), build_http(RetryPolicy()))

    def is_valid(day: date) -> bool:
        try:
            source.fetch(day)
        except NoValidCurveError:
            return False
        return True

    sys.stdout.write(f"last valid day: {last_good_day(is_valid, args.good, args.bad)}\n")
