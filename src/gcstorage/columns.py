"""Canonical column names shared by every generation source.

All power columns are average power in MW over the sample interval.
"""

from typing import Final

DEMAND: Final = "demand"
DIESEL_ENGINE: Final = "diesel_engine"
GAS_TURBINE: Final = "gas_turbine"
COMBINED_CYCLE: Final = "combined_cycle"
STEAM_TURBINE: Final = "steam_turbine"
WIND: Final = "wind"
SOLAR_PV: Final = "solar_pv"
HYDRO: Final = "hydro"

THERMAL: Final = (DIESEL_ENGINE, GAS_TURBINE, COMBINED_CYCLE, STEAM_TURBINE)
VARIABLE_RENEWABLE: Final = (WIND, SOLAR_PV)
POWER_COLUMNS: Final = (DEMAND, *THERMAL, WIND, SOLAR_PV, HYDRO)

TIME_INDEX: Final = "time_utc"
LOCAL_TZ: Final = "Atlantic/Canary"
