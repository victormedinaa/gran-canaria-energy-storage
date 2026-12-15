import pandas as pd
import pytest

from gcstorage import columns as col
from gcstorage.config import ReferenceConfig
from gcstorage.curtailment import CurtailmentBand
from gcstorage.reconcile import ReferenceYear, reconcile_year
from gcstorage.summary import compare_with_reference, period_totals


def hourly_index(start: str, hours: int) -> pd.DatetimeIndex:
    return pd.date_range(start, periods=hours, freq="1h", tz="UTC", name=col.TIME_INDEX)


def test_period_totals_hand_computed() -> None:
    index = hourly_index("2025-01-01", 4)
    band = CurtailmentBand(
        pd.Series([0.0, 0.0, 500.0, 500.0], index=index),
        pd.Series([0.0, 1000.0, 1000.0, 1000.0], index=index),
        pd.Series([0.0, 2000.0, 2000.0, 2000.0], index=index),
    )
    observed = pd.DataFrame(0.0, index=index, columns=list(col.POWER_COLUMNS))
    observed[col.WIND] = 3000.0
    observed[col.SOLAR_PV] = 1000.0
    totals = period_totals(band, observed, "year").loc[2025]
    assert totals["observed_renewable_gwh"] == pytest.approx(16.0)
    assert totals["curtailment_central_gwh"] == pytest.approx(3.0)
    assert totals["share_central"] == pytest.approx(3.0 / 19.0)
    assert totals["curtailment_low_gwh"] == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("published", "verdict"),
    [(1.0, "below"), (6.0, "inside"), (10.0, "above")],
)
def test_comparison_verdict(published: float, verdict: str) -> None:
    annual = pd.DataFrame(
        {
            "hours": [4380],
            "curtailment_low_gwh": [1.0],
            "curtailment_central_gwh": [2.0],
            "curtailment_high_gwh": [4.0],
            "share_low": [0.1],
            "share_central": [0.2],
            "share_high": [0.3],
        },
        index=pd.Index([2025], name="year"),
    )
    reference = ReferenceConfig(
        year=2025, curtailment_gwh=published, share_of_potential=0.2, citation="x"
    )
    row = compare_with_reference(annual, reference).iloc[0]
    assert verdict in row["verdict"]
    assert row["annualisation_factor"] == pytest.approx(2.0)
    assert row["central_over_published"] == pytest.approx(4.0 / published)


def test_reconcile_annualises_mean_power() -> None:
    index = hourly_index("2023-01-01", 48)
    hourly = pd.DataFrame(0.0, index=index, columns=list(col.POWER_COLUMNS))
    hourly[col.WIND] = 100.0
    hourly[col.COMBINED_CYCLE] = 300.0
    hourly[col.DEMAND] = 400.0
    reference = ReferenceYear(
        year=2023,
        source="test",
        url="https://example.test",
        gwh={"wind": 876.0, "total_generation": 3504.0},
        shares={"wind": 0.25},
    )
    table = reconcile_year(hourly, reference).set_index(["kind", "quantity"])
    assert table.loc[("gwh", "wind"), "sampled"] == pytest.approx(876.0)
    assert table.loc[("gwh", "total_generation"), "ratio"] == pytest.approx(1.0)
    assert table.loc[("gwh", "wind"), "standard_error"] == pytest.approx(0.0)
    assert table.loc[("share", "wind"), "sampled"] == pytest.approx(0.25)
