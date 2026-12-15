"""Validated run configuration loaded from YAML."""

from datetime import date
from pathlib import Path
from typing import Final, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from gcstorage.capacity import CapacityPoint


class Frozen(BaseModel):
    """Base model: immutable and strict about unknown keys."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class SiteConfig(Frozen):
    """A weather site; ERA5 values come from the grid cell containing it."""

    name: str
    latitude: float = Field(ge=27.5, le=28.5)
    longitude: float = Field(ge=-16.0, le=-15.0)


class SourceRouteConfig(Frozen):
    """A generation source used from ``start`` until the next route begins."""

    name: Literal["visiona", "esios"]
    start: date


DEFAULT_ROUTES: Final = (SourceRouteConfig(name="visiona", start=date(2010, 1, 1)),)
MIN_TABLE_POINTS: Final = 2


class DataConfig(Frozen):
    """Where observations and weather come from and which days to use.

    ``sources`` routes each local day to the generation source whose ``start`` is the
    latest one not after that day.

    With ``stride`` above one only every ``stride``-th local day is read, which gives an
    evenly spread sample of the window when the full download is not available.
    """

    sources: tuple[SourceRouteConfig, ...] = DEFAULT_ROUTES
    cache_dir: Path = Path("data/cache")
    start: date
    end: date
    stride: int = Field(1, ge=1)
    wind_sites: tuple[SiteConfig, ...]
    pv_sites: tuple[SiteConfig, ...]

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.end < self.start:
            raise ValueError("data.end is before data.start")
        starts = [route.start for route in self.sources]
        if not starts or starts != sorted(set(starts)):
            raise ValueError("data.sources must be non-empty with strictly increasing starts")
        if starts[0] > self.start:
            raise ValueError("the first source route must start on or before data.start")
        return self


class CapacityPointConfig(Frozen):
    """A sourced capacity value."""

    on: date
    wind_mw: float = Field(gt=0)
    solar_pv_mw: float = Field(gt=0)
    source: str

    def to_point(self) -> CapacityPoint:
        """Return the domain value object."""
        return CapacityPoint(self.on, self.wind_mw, self.solar_pv_mw, self.source)


class CapacityConfig(Frozen):
    """Which capacity variant normalises output."""

    kind: Literal["observed_peak", "tabulated", "tabulated_observed_floor"] = "observed_peak"
    window_days: int = Field(90, gt=0)
    quantile: float = Field(0.995, gt=0, le=1)
    points: tuple[CapacityPointConfig, ...] = ()

    @model_validator(mode="after")
    def _tables_have_points(self) -> "CapacityConfig":
        if self.kind != "observed_peak" and len(self.points) < MIN_TABLE_POINTS:
            raise ValueError(f"capacity kind {self.kind} needs at least two dated points")
        return self


FloorPeriod = Literal["season", "month"]


class CurtailmentConfig(Frozen):
    """Calibration criterion and uncertainty settings of the curtailment estimate.

    Attributes
    ----------
    floor_quantile
        Quantile of hourly thermal output, per year and ``floor_period``, taken as the
        thermal floor.
    floor_period
        ``season`` (default) or ``month``: the grouping over which the floor is taken.
    margins_mw
        Margins above the floor; an hour is unconstrained when thermal output exceeds
        floor plus margin. Every margin is one variant of the criterion.
    central_margin_mw
        The margin used for the central estimate; must be one of ``margins_mw``.
    curve_quantiles
        Low, central and high quantiles of capacity factor per wind-speed bin and of the
        PV performance ratio on unconstrained hours.
    """

    floor_quantile: float = Field(0.05, gt=0, lt=1)
    floor_period: FloorPeriod = "season"
    margins_mw: tuple[float, ...] = (20.0, 40.0, 80.0)
    central_margin_mw: float = 40.0
    curve_quantiles: tuple[float, float, float] = (0.25, 0.5, 0.75)
    wind_bin_width_ms: float = Field(0.5, gt=0)
    min_bin_hours: int = Field(5, gt=0)
    min_ghi_wm2: float = Field(100.0, ge=0)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.central_margin_mw not in self.margins_mw:
            raise ValueError("central_margin_mw must be one of margins_mw")
        low, central, high = self.curve_quantiles
        if not 0 < low <= central <= high < 1:
            raise ValueError("curve_quantiles must satisfy 0 < low <= central <= high < 1")
        return self


class ReferenceConfig(Frozen):
    """A published curtailment figure to compare against."""

    year: int
    curtailment_gwh: float = Field(gt=0)
    share_of_potential: float = Field(gt=0, lt=1)
    citation: str


CurtailmentInput = Literal["official_calibrated", "raw_estimate"]
ShapeName = Literal["central", "high", "neutral"]


class RunConfig(Frozen):
    """Top-level configuration of a curtailment run.

    ``curtailment_input`` chooses the hourly curtailment written for downstream use: the
    estimate calibrated to official monthly totals under capacity caps (needs official
    data for every month of the window), or the raw estimate band. ``calibration_shape``
    names the hourly shape of the calibrated input (see :mod:`gcstorage.shapes`).
    """

    name: str
    output_dir: Path
    data: DataConfig
    capacity: CapacityConfig = CapacityConfig()
    curtailment: CurtailmentConfig = CurtailmentConfig()
    reference: ReferenceConfig | None = None
    curtailment_input: CurtailmentInput = "official_calibrated"
    calibration_shape: ShapeName = "central"


def load_config(path: Path) -> RunConfig:
    """Read and validate a YAML run configuration.

    Raises
    ------
    FileNotFoundError
        If ``path`` does not exist.
    pydantic.ValidationError
        If the content does not match :class:`RunConfig`.
    """
    with path.open(encoding="utf-8") as handle:
        return RunConfig.model_validate(yaml.safe_load(handle))


class StorageSweepConfig(Frozen):
    """Plant ratings and the storage and efficiency values swept."""

    energy_mwh: tuple[float, ...] = Field(min_length=1)
    central_energy_mwh: float = Field(gt=0)
    pump_mw: float = Field(gt=0)
    turbine_mw: float = Field(gt=0)
    round_trip_efficiency: tuple[float, ...] = Field(min_length=1)
    central_efficiency: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def _central_is_swept(self) -> "StorageSweepConfig":
        if self.central_energy_mwh not in self.energy_mwh:
            raise ValueError("central_energy_mwh must be one of energy_mwh")
        if self.central_efficiency not in self.round_trip_efficiency:
            raise ValueError("central_efficiency must be one of round_trip_efficiency")
        return self


class ScenarioConfig(Frozen):
    """How the plant's machines relate to the thermal floor."""

    name: str
    rule: Literal["above_floor", "counts_toward_floor"]
    floor_relaxation_mw: float = Field(0.0, ge=0)


class ForecastConfig(Frozen):
    """Naive forecaster of the rolling policy."""

    persistence_weight: float = Field(0.5, ge=0, le=1)
    climatology_days: int = Field(28, ge=1)
    horizon_hours: int = Field(48, ge=24)


class ChiraConfig(Frozen):
    """Counterfactual Salto de Chira runs over calibrated hourly curtailment.

    The first scenario is the headline; it runs over every shape, policy and swept storage
    and efficiency value. The other scenarios run at the central values on the configured
    shape only.
    """

    name: str
    output_dir: Path
    run_config: Path
    conditions_dir: Path
    storage: StorageSweepConfig
    scenarios: tuple[ScenarioConfig, ...] = Field(min_length=1)
    shapes: tuple[ShapeName, ...] = Field(min_length=1)
    policies: tuple[Literal["greedy", "rolling", "perfect"], ...] = Field(min_length=1)
    forecast: ForecastConfig = ForecastConfig()


def load_chira_config(path: Path) -> ChiraConfig:
    """Read and validate a YAML Chira configuration.

    Raises
    ------
    FileNotFoundError
        If ``path`` does not exist.
    pydantic.ValidationError
        If the content does not match :class:`ChiraConfig`.
    """
    with path.open(encoding="utf-8") as handle:
        return ChiraConfig.model_validate(yaml.safe_load(handle))
