import json

import pandas as pd
import pytest

from gcstorage import columns as col
from gcstorage.emissions import co2_avoided, hourly_factors, parse_technology_totals
from gcstorage.errors import SchemaError

INDEX = pd.date_range("2025-06-01", periods=2, freq="1h", tz="UTC")
FACTORS = pd.Series(
    {col.DIESEL_ENGINE: 0.7, col.GAS_TURBINE: 1.1, col.COMBINED_CYCLE: 0.6, col.STEAM_TURBINE: 0.9}
)


def thermal(diesel: float, gas: float, combined: float, steam: float) -> pd.DataFrame:
    row = {
        col.DIESEL_ENGINE: diesel,
        col.GAS_TURBINE: gas,
        col.COMBINED_CYCLE: combined,
        col.STEAM_TURBINE: steam,
    }
    return pd.DataFrame([row, row], index=INDEX)


def test_pro_rata_uses_the_hour_average_intensity() -> None:
    output = thermal(100.0, 0.0, 100.0, 0.0)
    factors = hourly_factors(INDEX, {2025: FACTORS})
    avoided = co2_avoided(pd.Series(10.0, index=INDEX), output, factors, "pro_rata")
    assert avoided.tolist() == pytest.approx([6.5, 6.5])


def test_most_emitting_first_takes_the_dirtiest_running_unit() -> None:
    output = thermal(100.0, 5.0, 100.0, 0.0)
    factors = hourly_factors(INDEX, {2025: FACTORS})
    avoided = co2_avoided(pd.Series(10.0, index=INDEX), output, factors, "most_emitting_first")
    assert avoided.tolist() == pytest.approx([5 * 1.1 + 5 * 0.7] * 2)


def test_redata_totals_are_parsed_per_technology() -> None:
    titles = ["Motor combustión interna", "Turbina de gas", "Turbina de vapor", "Ciclo combinado"]
    body = json.dumps(
        {
            "included": [
                {"attributes": {"title": title, "values": [{"value": float(i + 1)}]}}
                for i, title in enumerate([*titles, "Eólica"])
            ]
        }
    )
    totals = parse_technology_totals(body)
    assert totals[col.STEAM_TURBINE] == 3.0
    assert col.WIND not in totals.index


def test_redata_body_without_a_technology_is_rejected() -> None:
    body = json.dumps({"included": [{"attributes": {"title": "Turbina de gas", "values": []}}]})
    with pytest.raises(SchemaError, match="lacks"):
        parse_technology_totals(body)
