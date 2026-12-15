"""CO2 factors per thermal technology and the CO2 avoided by displacing thermal output.

Factors are Canary-wide: REE's REData reports CO2 and generation by technology for the
Canary Islands system (geo 8742) per year, and each factor is that year's emissions over
generation. They are applied to Gran Canaria's own hourly technology mix, so the mix is
island-specific and the factors are not. REE's island-level CO2 indicator (e·sios 10356)
exists but its monthly requests failed with timeouts and HTTP 504 on 2026-12-15.

Two displacement orders bracket which units would have been backed off: ``pro_rata``
values displaced energy at the hour's average thermal intensity; ``most_emitting_first``
takes it from the technology with the highest factor first.
"""

import json
from collections.abc import Mapping
from typing import Final, Literal

import numpy as np
import pandas as pd

from gcstorage import columns as col
from gcstorage.cache import RawCache
from gcstorage.errors import MissingCacheError, SchemaError
from gcstorage.http import PoliteHttp

REDATA_URL: Final = "https://apidatos.ree.es/es/datos/generacion/{widget}"
EMISSIONS_WIDGET: Final = "no-renovables-detalle-emisiones-CO2"
GENERATION_WIDGET: Final = "estructura-generacion"
CANARY_GEO_ID: Final = 8742
REDATA_TITLES: Final[Mapping[str, str]] = {
    "Motor combustión interna": col.DIESEL_ENGINE,
    "Turbina de gas": col.GAS_TURBINE,
    "Turbina de vapor": col.STEAM_TURBINE,
    "Ciclo combinado": col.COMBINED_CYCLE,
}
DisplacementOrder = Literal["pro_rata", "most_emitting_first"]


class CanaryEmissionFactors:
    """Yearly REData emissions and generation by technology for the Canary system."""

    def __init__(self, cache: RawCache, http: PoliteHttp | None = None) -> None:
        self._cache = cache
        self._http = http

    @staticmethod
    def cache_key(widget: str, year: int) -> str:
        """Return the cache key of one widget-year response."""
        return f"redata/{widget}/{CANARY_GEO_ID}/{year}.json"

    def fetch(self, year: int) -> None:
        """Download emissions and generation for ``year`` unless cached."""
        for widget in (EMISSIONS_WIDGET, GENERATION_WIDGET):
            key = self.cache_key(widget, year)
            if self._cache.contains(key):
                continue
            if self._http is None:
                raise MissingCacheError("this archive was built without an HTTP client")
            body = self._http.get_text(
                REDATA_URL.format(widget=widget),
                {
                    "start_date": f"{year}-01-01T00:00",
                    "end_date": f"{year}-12-31T23:59",
                    "time_trunc": "year",
                    "geo_trunc": "electric_system",
                    "geo_limit": "canarias",
                    "geo_ids": str(CANARY_GEO_ID),
                },
            )
            parse_technology_totals(body)
            self._cache.write(key, body)

    def factors(self, year: int) -> pd.Series:
        """Return tCO2/MWh per thermal technology for ``year``.

        Raises
        ------
        MissingCacheError
            If the year is not cached; the message names the download command.
        """
        keys = [self.cache_key(widget, year) for widget in (EMISSIONS_WIDGET, GENERATION_WIDGET)]
        if not all(self._cache.contains(key) for key in keys):
            raise MissingCacheError(
                f"no REData emission factors cached for {year}; run "
                "`uv run gcstorage download --only emission-factors`"
            )
        emitted = parse_technology_totals(self._cache.read(keys[0]))
        generated = parse_technology_totals(self._cache.read(keys[1]))
        return (emitted / generated).rename("t_per_mwh")


def parse_technology_totals(body: str) -> pd.Series:
    """Return the yearly value per thermal technology from a REData response.

    Raises
    ------
    SchemaError
        If the body is not the expected structure or a technology is missing.
    """
    try:
        included = json.loads(body)["included"]
        totals = {
            REDATA_TITLES[item["attributes"]["title"]]: float(
                sum(value["value"] for value in item["attributes"]["values"])
            )
            for item in included
            if item["attributes"]["title"] in REDATA_TITLES
        }
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise SchemaError(f"unexpected REData body: {type(error).__name__}") from error
    missing = set(REDATA_TITLES.values()) - set(totals)
    if missing:
        raise SchemaError(f"REData body lacks {sorted(missing)}")
    return pd.Series(totals).reindex(list(col.THERMAL))


def hourly_factors(index: pd.DatetimeIndex, yearly: Mapping[int, pd.Series]) -> pd.DataFrame:
    """Return each hour's factor per technology, from the factors of its UTC year."""
    rows = [yearly[year].to_numpy() for year in index.year]
    return pd.DataFrame(np.vstack(rows), index=index, columns=list(col.THERMAL))


def co2_avoided(
    displaced_mw: pd.Series,
    thermal_by_technology: pd.DataFrame,
    factors: pd.DataFrame,
    order: DisplacementOrder,
) -> pd.Series:
    """Return tCO2 avoided per hour by displacing ``displaced_mw`` of thermal output.

    Parameters
    ----------
    displaced_mw
        Thermal energy displaced in each hour, MW (MWh in the hour).
    thermal_by_technology
        Observed output per thermal technology, MW, columns ``col.THERMAL``.
    factors
        tCO2/MWh per technology and hour, same shape.
    order
        ``pro_rata`` or ``most_emitting_first``.
    """
    output = thermal_by_technology[list(col.THERMAL)].clip(lower=0.0).to_numpy()
    rates = factors[list(col.THERMAL)].to_numpy()
    displaced = displaced_mw.to_numpy()
    if order == "pro_rata":
        total = output.sum(axis=1)
        average = np.divide(
            (output * rates).sum(axis=1), total, where=total > 0, out=np.zeros(len(total))
        )
        return pd.Series(displaced * average, index=displaced_mw.index)
    ranking = np.argsort(-rates, axis=1)
    sorted_output = np.take_along_axis(output, ranking, axis=1)
    sorted_rates = np.take_along_axis(rates, ranking, axis=1)
    before = np.cumsum(sorted_output, axis=1) - sorted_output
    taken = np.clip(displaced[:, None] - before, 0.0, sorted_output)
    return pd.Series((taken * sorted_rates).sum(axis=1), index=displaced_mw.index)
