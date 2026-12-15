"""Agreement between two generation sources on the instants both report."""

from typing import Final

import numpy as np
import pandas as pd

from gcstorage import columns as col

MAX_LAG_STEPS: Final = 15


def compare_sources(reference: pd.DataFrame, candidate: pd.DataFrame) -> pd.DataFrame:
    """Per column, compare ``candidate`` with ``reference`` on their shared index.

    Returns
    -------
    pandas.DataFrame
        One row per power column: ``samples``, ``reference_mean_mw``,
        ``candidate_mean_mw``, ``energy_ratio`` (candidate over reference),
        ``mean_abs_diff_mw``, ``correlation`` and ``best_lag_steps``: the shift of the
        candidate in time, within plus or minus ``MAX_LAG_STEPS`` native steps, that
        maximises correlation (0 means the time stamps are aligned).
    """
    shared = reference.index.intersection(candidate.index)
    rows = []
    for name in col.POWER_COLUMNS:
        ref = reference.loc[shared, name]
        cand = candidate.loc[shared, name]
        rows.append(
            {
                "column": name,
                "samples": len(shared),
                "reference_mean_mw": float(ref.mean()),
                "candidate_mean_mw": float(cand.mean()),
                "energy_ratio": _ratio(float(cand.sum()), float(ref.sum())),
                "mean_abs_diff_mw": float((cand - ref).abs().mean()),
                "correlation": _corr(ref, cand),
                "best_lag_steps": _best_lag(reference[name], candidate[name]),
            }
        )
    return pd.DataFrame(rows).set_index("column")


def _ratio(numerator: float, denominator: float) -> float:
    return numerator / denominator if denominator else float("nan")


def _corr(first: pd.Series, second: pd.Series) -> float:
    if first.std() == 0 or second.std() == 0:
        return float("nan")
    return float(first.corr(second))


def _best_lag(reference: pd.Series, candidate: pd.Series) -> float:
    step = pd.Timedelta(pd.Series(reference.index).diff().dropna().median())
    scores = {}
    for lag in range(-MAX_LAG_STEPS, MAX_LAG_STEPS + 1):
        shifted = candidate.shift(freq=step * lag)
        joined = pd.concat([reference, shifted], axis=1, join="inner").dropna()
        scores[lag] = _corr(joined.iloc[:, 0], joined.iloc[:, 1])
    valid = {lag: score for lag, score in scores.items() if not np.isnan(score)}
    return float(max(valid, key=lambda lag: valid[lag])) if valid else float("nan")
