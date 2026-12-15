"""Monthly and annual comparison of the curtailment estimate with official figures,
and diagnostics of why the estimate falls short.

Energy for a month that the estimate covers only in part is annualised to the whole month
by ``hours_in_month / hours_covered``. Shares are curtailment over potential wind and PV
energy, potential being observed output plus curtailment.
"""

from typing import Final

import pandas as pd

from gcstorage import columns as col
from gcstorage.calibration import (
    MWH_PER_GWH,
    MonthlyCalibratedCurtailment,
    hours_in_month,
    renewable_headroom,
)
from gcstorage.config import CurtailmentConfig, ReferenceConfig
from gcstorage.curtailment import (
    CurtailmentBand,
    EstimationInputs,
    thermal_floor,
    unconstrained_hours,
)
from gcstorage.official import MONTH_LABEL, local_month_labels
from gcstorage.weather import WIND_SPEED

HIGH_WIND_QUANTILE: Final = 0.75
BOUNDS: Final = ("low", "central", "high")


def monthly_comparison(
    raw: CurtailmentBand,
    calibration: MonthlyCalibratedCurtailment,
    observed: pd.DataFrame,
    official: pd.DataFrame,
) -> pd.DataFrame:
    """Return one row per month: official, raw estimate and calibrated energy in GWh.

    Columns: ``hours_covered``, ``hours_in_month``, ``official_{rtt,balance,total}_gwh``,
    ``raw_{low,central,high}_gwh``, ``calibrated_gwh``, ``observed_renewable_gwh``,
    ``calibrated_residual_gwh``, ``hours_capped``, ``official_share``,
    ``raw_share_central``, ``official_in_raw_band``.
    """
    frame = raw.to_frame().add_prefix("raw_")
    frame["calibrated"] = calibration.calibrated.central
    frame["observed_renewable"] = observed.loc[frame.index, list(col.VARIABLE_RENEWABLE)].sum(
        axis=1
    )
    labels = local_month_labels(pd.DatetimeIndex(frame.index))
    grouped = frame.groupby(labels.to_numpy())
    covered = grouped.size()
    full = pd.Series({label: hours_in_month(label) for label in covered.index})
    energy = grouped.sum().mul(full / covered, axis=0) / MWH_PER_GWH
    energy.columns = [f"{name}_gwh" for name in energy.columns]
    table = pd.concat(
        [
            covered.rename("hours_covered"),
            full.rename("hours_in_month"),
            (official.reindex(covered.index) / MWH_PER_GWH).rename(
                columns=lambda name: "official_" + name.replace("_mwh", "_gwh")
            ),
            energy,
        ],
        axis=1,
    )
    table["calibrated_residual_gwh"] = calibration.factors["residual_mwh"] / MWH_PER_GWH
    table["hours_capped"] = calibration.factors["hours_capped"]
    table["official_share"] = _share(table["official_total_gwh"], table)
    table["raw_share_central"] = _share(table["raw_central_gwh"], table)
    table["official_in_raw_band"] = table["official_total_gwh"].between(
        table["raw_low_gwh"], table["raw_high_gwh"]
    )
    table.index.name = MONTH_LABEL
    return table


def annual_comparison(monthly: pd.DataFrame, press: ReferenceConfig | None) -> pd.DataFrame:
    """Return each year's energy and share for every series, with the press figure.

    The press row appears only for ``press.year``. ``ratio_to_official`` is relative to the
    same year's official total. Partial years sum only the months covered.
    """
    years = pd.Index([label[:4] for label in monthly.index], name="year")
    tables = [
        _year_rows(int(year), rows, press) for year, rows in monthly.groupby(years.to_numpy())
    ]
    return pd.concat(tables, ignore_index=True)


def _year_rows(year: int, monthly: pd.DataFrame, press: ReferenceConfig | None) -> pd.DataFrame:
    totals = monthly.sum(numeric_only=True)
    observed = float(totals["observed_renewable_gwh"])
    rows = [("official e·sios total (2202)", float(totals["official_total_gwh"]))]
    rows += [(f"raw estimate {b}", float(totals[f"raw_{b}_gwh"])) for b in BOUNDS]
    rows.append(("calibrated estimate", float(totals["calibrated_gwh"])))
    rows.append(("calibration residual", float(totals["calibrated_residual_gwh"])))
    table = pd.DataFrame(rows, columns=["series", "gwh"])
    table["share_of_potential"] = (table["gwh"] / (observed + table["gwh"])).where(
        table["series"] != "calibration residual"
    )
    if press is not None and press.year == year:
        press_row = {
            "series": "press figure",
            "gwh": press.curtailment_gwh,
            "share_of_potential": press.share_of_potential,
        }
        table = pd.concat([table, pd.DataFrame([press_row])], ignore_index=True)
    table.insert(0, "months", len(monthly))
    table.insert(0, "year", year)
    table["observed_renewable_gwh"] = observed
    table["ratio_to_official"] = table["gwh"] / float(totals["official_total_gwh"])
    return table


def security_rule_diagnostics(
    inputs: EstimationInputs, settings: CurtailmentConfig, official: pd.DataFrame
) -> pd.DataFrame:
    """Per month, how the estimator's criterion treats hours when wind is high.

    High-wind hours are those above the year's ``HIGH_WIND_QUANTILE`` of ERA5 100 m wind
    speed, when curtailment is most likely. Columns: ``official_total_gwh``,
    ``rtt_share`` (technical-restriction part of the official total),
    ``constrained_ceiling_gwh`` (capacity minus observed wind and PV, summed over the
    hours the criterion marks possibly curtailed and annualised to the month: the most
    the estimate could ever report; below the official total it proves that official
    curtailment also falls on hours the criterion treats as uncurtailed),
    ``constrained_fraction`` (all hours the criterion marks as possibly curtailed),
    ``high_wind_in_calibration_set`` (fraction of high-wind hours the criterion marks
    unconstrained and so uses to fit the power curve), ``thermal_floor_mw``,
    ``thermal_month_floor_mw`` (the same quantile taken per calendar month),
    ``thermal_high_wind_mw`` (median thermal output on high-wind hours),
    ``headroom_high_wind_mw`` (that median minus the criterion's floor) and
    ``headroom_to_month_floor_mw`` (that median minus the monthly floor).
    """
    thermal = inputs.thermal
    floor = thermal_floor(thermal, settings.floor_quantile, settings.floor_period)
    month_floor = thermal_floor(thermal, settings.floor_quantile, "month")
    free = unconstrained_hours(thermal, floor, settings.central_margin_mw)
    speed = inputs.weather[WIND_SPEED]
    high_wind = speed >= speed.quantile(HIGH_WIND_QUANTILE)
    room = renewable_headroom(inputs)
    frame = pd.DataFrame(
        {
            "constrained_room": room.where(~free, 0.0),
            "constrained": ~free,
            "free_high": free.where(high_wind),
            "floor": floor,
            "month_floor": month_floor,
            "thermal_high": thermal.where(high_wind),
        }
    )
    grouped = frame.groupby(local_month_labels(pd.DatetimeIndex(frame.index)).to_numpy())
    labels = grouped.size()
    scale = pd.Series({label: hours_in_month(label) for label in labels.index}) / labels
    table = pd.DataFrame(
        {
            "official_total_gwh": official["total_mwh"] / MWH_PER_GWH,
            "constrained_ceiling_gwh": grouped["constrained_room"].sum() * scale / MWH_PER_GWH,
            "rtt_share": official["rtt_mwh"] / official["total_mwh"],
            "constrained_fraction": grouped["constrained"].mean(),
            "high_wind_in_calibration_set": grouped["free_high"].mean(),
            "thermal_floor_mw": grouped["floor"].mean(),
            "thermal_month_floor_mw": grouped["month_floor"].mean(),
            "thermal_high_wind_mw": grouped["thermal_high"].median(),
        }
    ).dropna(subset=["constrained_fraction"])
    table["headroom_high_wind_mw"] = table["thermal_high_wind_mw"] - table["thermal_floor_mw"]
    table["headroom_to_month_floor_mw"] = (
        table["thermal_high_wind_mw"] - table["thermal_month_floor_mw"]
    )
    table.index.name = MONTH_LABEL
    return table


def capacity_plausibility(inputs: EstimationInputs, calibrated: CurtailmentBand) -> pd.DataFrame:
    """Per month, how often calibrated curtailment exceeds the hour's renewable headroom.

    Headroom is :func:`gcstorage.calibration.renewable_headroom`. Columns:
    ``hours_above_capacity_fraction`` and ``excess_gwh``, the energy above headroom.
    """
    room = renewable_headroom(inputs)
    excess = (calibrated.central.reindex(room.index) - room).clip(lower=0.0)
    grouped = excess.groupby(local_month_labels(pd.DatetimeIndex(excess.index)).to_numpy())
    table = pd.DataFrame(
        {
            "hours_above_capacity_fraction": grouped.apply(lambda s: float((s > 0).mean())),
            "excess_gwh": grouped.sum() / MWH_PER_GWH,
        }
    )
    table.index.name = MONTH_LABEL
    return table


def rank_correlations(diagnostics: pd.DataFrame) -> pd.Series:
    """Spearman correlation of each diagnostic with official monthly curtailment.

    Computed as the Pearson correlation of average ranks, which equals Spearman's rho.
    """
    ranks = diagnostics.rank()
    return ranks.drop(columns=["official_total_gwh"]).corrwith(ranks["official_total_gwh"])


def _share(curtailed: pd.Series, table: pd.DataFrame) -> pd.Series:
    return curtailed / (table["observed_renewable_gwh"] + curtailed)


def capacity_by_month(
    observed: pd.DataFrame, used: pd.DataFrame, table: pd.DataFrame | None
) -> pd.DataFrame:
    """Return the capacity behind the headroom cap, per Canary-local month and technology.

    Each value is the month's maximum of an hourly series in MW: ``table_mw`` (the cited
    table, interpolated; NaN when the config uses no table), ``observed_max_mw`` (observed
    output) and ``used_mw`` (the capacity the estimate and the cap used). Rows are indexed by
    month and ``technology`` (``wind``, ``solar_pv``).

    Parameters
    ----------
    observed, used
        Hourly observed output and used capacity, columns ``wind`` and ``solar_pv``.
    table
        Hourly table capacity on the same columns, or ``None``.
    """
    labels = local_month_labels(pd.DatetimeIndex(used.index)).to_numpy()
    series = {
        "table_mw": table.reindex(used.index) if table is not None else used.where(used.isna()),
        "observed_max_mw": observed.reindex(used.index),
        "used_mw": used,
    }
    columns = {
        name: frame[list(col.VARIABLE_RENEWABLE)].groupby(labels).max().stack()
        for name, frame in series.items()
    }
    table_out = pd.DataFrame(columns)
    table_out.index.names = [MONTH_LABEL, "technology"]
    return table_out
