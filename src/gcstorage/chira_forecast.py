"""Why the rolling plan delivers less than greedy: the same plan on better forecasts.

At the central point (first shape, central storage and efficiency, headline scenario) the
rolling policy runs with four forecasters: the naive one it uses for the results; an
oracle that returns the realised limits; and two splits that take one limit from the
oracle and the other from the naive forecaster. Greedy and perfect foresight run on the
same limits as references. Every row is the ``total`` row of
:func:`gcstorage.chira_metrics.dispatch_metrics`.
"""

from typing import Final

import pandas as pd

from gcstorage.chira import central_plant, headline_limits, load_chira_inputs, naive_forecaster
from gcstorage.chira_metrics import TOTAL_LABEL, dispatch_metrics
from gcstorage.config import ChiraConfig, ForecastConfig
from gcstorage.forecast import Forecaster, OracleForecaster, SplitForecaster
from gcstorage.policies import (
    GreedyPolicy,
    PerfectForesightPolicy,
    RollingPolicy,
    StoragePolicy,
)
from gcstorage.provenance import NO_SAMPLING, write_run_metadata
from gcstorage.storage import DispatchLimits, StorageSpec, check_dispatch

DIAGNOSTIC_FILE: Final = "forecast_diagnostic.csv"
DIAGNOSTIC_METADATA: Final = "forecast_diagnostic_run.json"


def diagnostic_forecasters(limits: DispatchLimits, naive: Forecaster) -> dict[str, Forecaster]:
    """Return the naive, oracle and two split forecasters, keyed by name."""
    oracle = OracleForecaster(limits)
    return {
        "naive": naive,
        "oracle": oracle,
        "oracle_displaceable": SplitForecaster(absorbable=naive, displaceable=oracle),
        "oracle_absorbable": SplitForecaster(absorbable=oracle, displaceable=naive),
    }


def forecast_diagnostic(
    limits: DispatchLimits, plant: StorageSpec, forecast: ForecastConfig
) -> pd.DataFrame:
    """Return one total row per run: greedy, perfect and rolling on each forecaster."""
    policies: dict[str, StoragePolicy] = {
        "greedy": GreedyPolicy(),
        "perfect": PerfectForesightPolicy(),
    }
    for name, forecaster in diagnostic_forecasters(limits, naive_forecaster(forecast)).items():
        policies[f"rolling_{name}"] = RollingPolicy(forecaster, forecast.horizon_hours)
    totals = {}
    for name, policy in policies.items():
        dispatch = policy.dispatch(limits, plant)
        check_dispatch(dispatch, limits, plant)
        totals[name] = dispatch_metrics(dispatch, limits, plant, {}).loc[TOTAL_LABEL]
    return pd.DataFrame(totals).T.rename_axis("run")


def run_forecast_diagnostic(config: ChiraConfig) -> pd.DataFrame:
    """Run :func:`forecast_diagnostic` on the headline inputs and write it with metadata."""
    inputs = load_chira_inputs(config)
    limits = headline_limits(inputs.conditions[config.shapes[0]], config)
    table = forecast_diagnostic(limits, central_plant(config), config.forecast)
    out = config.output_dir
    out.mkdir(parents=True, exist_ok=True)
    table.to_csv(out / DIAGNOSTIC_FILE, float_format="%.4f")
    write_run_metadata(out, config, DIAGNOSTIC_METADATA, NO_SAMPLING)
    return table
