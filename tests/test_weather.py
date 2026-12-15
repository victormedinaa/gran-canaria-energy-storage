import json
from datetime import date

import pytest

from gcstorage.errors import SchemaError
from gcstorage.weather import SHORTWAVE, WIND_SPEED, parse_archive_body, year_chunks


def archive_body(units: dict[str, str] | None = None) -> str:
    return json.dumps(
        {
            "hourly_units": units or {"time": "iso8601", WIND_SPEED: "m/s", SHORTWAVE: "W/m²"},
            "hourly": {
                "time": ["2024-06-01T10:00", "2024-06-01T11:00", "2024-06-01T12:00"],
                WIND_SPEED: [5.0, 6.0, 7.0],
                SHORTWAVE: [100.0, 400.0, 800.0],
            },
        }
    )


def test_radiation_is_shifted_to_the_hour_it_describes() -> None:
    frame = parse_archive_body(archive_body())
    assert frame[SHORTWAVE].iloc[0] == 400.0
    assert frame[WIND_SPEED].iloc[0] == 5.0
    assert str(frame.index.tz) == "UTC"


def test_wrong_units_are_rejected() -> None:
    with pytest.raises(SchemaError, match="units"):
        parse_archive_body(archive_body({WIND_SPEED: "km/h", SHORTWAVE: "W/m²"}))


def test_year_chunks_cover_range_without_gaps() -> None:
    chunks = year_chunks(date(2018, 12, 31), date(2020, 3, 1))
    assert chunks == [
        (date(2018, 12, 31), date(2018, 12, 31)),
        (date(2019, 1, 1), date(2019, 12, 31)),
        (date(2020, 1, 1), date(2020, 3, 1)),
    ]
