import json

import pytest

from gcstorage.errors import SchemaError
from gcstorage.indicator_info import summarise_indicator


def test_summary_counts_values_per_geo_and_reads_the_step() -> None:
    body = json.dumps(
        {
            "indicator": {
                "id": 1485,
                "name": "Potencia instalada de generación eólica",
                "tiempo": [{"name": "Mes"}],
                "values": [
                    {"geo_id": 8795, "geo_name": "Gran Canaria", "datetime_utc": "2025-02-01"},
                    {"geo_id": 8795, "geo_name": "Gran Canaria", "datetime_utc": "2025-01-01"},
                    {"geo_id": 8742, "geo_name": "Canarias", "datetime_utc": "2025-01-01"},
                ],
            }
        }
    )
    summary = summarise_indicator(body)
    assert summary.geos == {"8795: Gran Canaria": 2, "8742: Canarias": 1}
    assert summary.granularity == ("Mes",)
    assert (summary.first, summary.last) == ("2025-01-01", "2025-02-01")
    assert "1485" in summary.describe()


def test_summary_rejects_unexpected_body() -> None:
    with pytest.raises(SchemaError):
        summarise_indicator('{"other": 1}')
