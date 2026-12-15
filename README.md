# gran-canaria-energy-storage

[![CI](https://github.com/victormedinaa/gran-canaria-energy-storage/actions/workflows/ci.yml/badge.svg)](https://github.com/victormedinaa/gran-canaria-energy-storage/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)

Hour-by-hour estimate of how much wind and solar energy the isolated Gran Canaria
power system throws away, built on Red Eléctrica's observed 5-minute dispatch and ERA5
weather, as the input to a counterfactual of the Salto de Chira pumped-storage plant.

## Question

The headline period is January 2025 to October 2026: the 22 months for which REE
publishes official monthly curtailment for Gran Canaria. 2019 to 2024 are context only.

1. How much renewable energy does the island lose to curtailment, hour by hour? No
   public hourly series exists. I estimate it from weather-driven potential output as a
   range, test it against REE's official monthly totals, and calibrate it to them under
   a capacity cap. Before 2025 there are no official totals, so the raw estimate is all
   there is, and I label it a lower bound.
2. How much thermal generation and CO2 would a plant with Salto de Chira's published
   specification (200 MW turbine, 220 MW pump, 3.5 GWh) have displaced under different
   operating policies? Salto de Chira is not operating, so every storage number will be
   a counterfactual on observed data.

This branch answers the data and curtailment half. The storage model and dispatch
policies are not written yet, so the storage columns below stay `pending`.

## Results so far

**The REE feed is average power in MW, and its annual totals match the official
statistics within about 2 %.** Every fourth day of 2023 (92 days), annualised, against
the Anuario Energético de Canarias 2023 (energy put into the grid, Tablas 60 and 62):

| Gran Canaria 2023, GWh | This feed (every 4th day) | Anuario 2023 | Ratio |
|---|---:|---:|---:|
| Total generation | 3,383 ± 23 | 3,326 | 1.017 |
| Combined cycle | 1,824 ± 41 | 1,800 | 1.013 |
| Wind | 642 ± 50 | 634 | 1.013 |
| Steam turbine | 610 ± 17 | 612 | 0.997 |
| Solar PV | 141 ± 5 | 130 | 1.086 |
| Diesel engines | 123 ± 10 | 110 | 1.115 |
| Gas turbines | 43 ± 9 | 39 | 1.095 |

± is one standard error from the spread of daily means. For 2025 (every fourth day to
10 December, 86 days) annualised demand is 3,435 ± 25 GWh against 3,383 GWh derived from
REE's 2025 Canary leaflet, and every technology's share of generation is within 1.4
percentage points of REE's. Source: `results/reconcile/units_2023.csv` and
`units_2025.csv`.

**Official 2025 curtailment is 214.9 GWh, 19.2 % of potential wind and PV, and my
weather-driven estimate finds only a quarter of it.** REE's e·sios indicator 2202 gives
monthly curtailment for Gran Canaria; it matches the 215 GWh and 19.2 % reported in the
press. The estimate runs on every hour of 2025 read from e·sios:

| 2025, wind + PV | GWh | Share of potential | Ratio to official |
|---|---:|---:|---:|
| Official, e·sios 2202 | 214.9 | 19.2 % | 1.00 |
| Raw estimate, central | 56.7 | 5.9 % | 0.26 |
| Raw estimate, range | 5.8 to 188.0 | 0.6 % to 17.2 % | 0.03 to 0.87 |
| Calibrated under capacity caps | 214.4 | 19.2 % | 0.998 |
| Official energy no hour had room for | 0.5 | | 0.002 |

The official total lies above the estimated range for the year and in 9 of 12 months.
The calibrated series keeps the estimate's hourly shape and rescales each month to the
official total, with one constraint: no hour may exceed the estimated wind plus PV
capacity minus observed output. An hour that would is held at that cap, and its excess
moves to the month's other hours in proportion to the shape. In 2025, 491 of 8,733
hours sit at the cap. In January the central shape is non-zero on only 54 hours and all
of them reach the cap, so 0.5 of the month's 11.3 GWh fits nowhere; I report it as a
residual instead of inventing hours for it. With a monthly thermal floor the shape is
wider and every 2025 month fits, with 535 hours capped
(`results/official_2025_month_floor/`). The calibrated series is the default hourly
curtailment input downstream, with the raw estimate written beside it. Source:
`results/official_2025/annual_comparison.csv`, `monthly_comparison.csv` and
`calibration_factors.csv`.

![Official vs estimate](docs/figures/official_vs_estimate_2025.png)

**Almost all official curtailment is booked as "Balance", not as technical
restrictions.** e·sios splits indicator 2202, "Energía Renovable No Integrable por
restricciones técnicas en tiempo real Total SNP", into 2200 ("... RTT SNP") and 2201
("... Balance SNP"). Balance holds 99.7 % of the 2025 total (214.2 of 214.9 GWh) and
99.8 % of January to October 2026 (145.1 of 145.4 GWh), from
`results/official_erni/annual_mwh.csv`. I read Balance as renewable energy in excess of
what the system could absorb at that moment, which is the energy storage and load
shifting can address, and RTT as energy held back by network or security restrictions.
That reading is mine. REE's methodology note for these indicators ([e·sios document
3254](https://api.esios.ree.es/documents/3254/download?locale=es)) does not define
either term. It estimates the energy as "la diferencia entre la producción real y la
señal de producible durante los periodos de reducción de producción comunicados por el
Operador del Sistema a cada uno de los Centros de Control de Generación", "desglosado
según los tipos de reducción de la producción recogidos en el PO SENP 3.7". I have not
read that operating procedure.

**The two REE feeds agree once one clock is fixed.** On 87 shared days of 2025, e·sios
and the public endpoint agree per technology to within 0.5 % in energy, with 5-minute
correlation of 0.998 or higher, after moving e·sios one hour later. Its Canary time
stamps run one hour early: PV peaked at 11.9 h UTC against solar noon near 13 h
(`results/crosscheck/visiona_vs_esios_2025.csv`).

| Counterfactual: Salto de Chira is not operating | 2019 to 2024 (context) | 2025 | Jan to Oct 2026 |
|---|---:|---:|---:|
| Official curtailment (GWh) | not published | 214.9 | 145.4 |
| Calibrated hourly curtailment (GWh) | none, raw estimate only (lower bound) | 214.4 | pending |
| Thermal displaced, CO2 avoided, by policy | not in scope | pending | pending |

## Quickstart

```bash
git clone https://github.com/victormedinaa/gran-canaria-energy-storage
cd gran-canaria-energy-storage
uv sync
uv run gcstorage smoke
```

`smoke` runs offline on the committed week (local days 2024-06-01 to 2024-06-07): it
merges the 5-minute files into hours, fits the curtailment model on that week only,
writes `results/smoke/` and `docs/figures/smoke_curtailment.png`, and prints one row. It
takes about 2 s on a laptop CPU. A week is too short to fit the model well, so the
printed numbers are a pipeline check and not a result.

![Smoke week](docs/figures/smoke_curtailment.png)

`uv run gcstorage --help` and `uv run gcstorage COMMAND --help` document every option.
A command that needs data missing from the cache stops and prints the download command.

## Reproducing the numbers

Requests are paced at one per second, cached on disk with a SHA-256 per file, and
resumable: rerunning a download skips cached days.

```bash
# Unit check, every 4th day: about 90 s of download per year, then seconds
uv run gcstorage download --start 2023-01-01 --end 2023-12-31 --stride 4 --only generation
uv run gcstorage reconcile --year 2023 --stride 4
uv run gcstorage download --start 2025-01-01 --end 2025-12-10 --stride 4 --only generation
uv run gcstorage reconcile --year 2025 --stride 4 --end 2025-12-10

# Official monthly curtailment; needs ESIOS_TOKEN in .env; 6 requests, seconds
uv run gcstorage download --only official
uv run gcstorage official-series

# 2025 against official curtailment
# e·sios: 12 months x 8 indicators = 96 requests at about 4.2 s, about 7 min
uv run gcstorage download --config configs/esios_2025.yaml
uv run gcstorage compare-official --config configs/esios_2025.yaml \
  --output-dir results/official_2025 --figure docs/figures/official_vs_estimate_2025.png
uv run gcstorage compare-official --config configs/esios_2025_month_floor.yaml \
  --output-dir results/official_2025_month_floor \
  --figure docs/figures/official_vs_estimate_2025_month_floor.png
uv run gcstorage crosscheck

# Headline period, January 2025 to October 2026 (not run yet)
# e·sios: 22 months x 8 indicators = 176 requests at about 4.2 s, about 12 min
uv run gcstorage download --only generation
uv run gcstorage download --only weather
uv run gcstorage curtailment
uv run gcstorage compare-official

# Context, 2019 to 2024, raw estimate only (not run yet)
# 2,192 days at 1 request/s, about 37 min, less for days already cached
uv run gcstorage download --config configs/context_2019_2024.yaml
uv run gcstorage curtailment --config configs/context_2019_2024.yaml
```

The committed 2025 results were computed from e·sios months cached before the fetch
window started two hours early; each month lacks its first local hour (8,733 of 8,760
hours). The cache key has since changed, so the download above fetches them again.

`gcstorage last-day --good 2025-12-05 --bad 2025-12-15` confirms that the REE service's
last valid day is 2025-12-10; from 2025-12-11 it answers `curva GCANARIA5M no valida`.

## Method

```mermaid
flowchart LR
  R[REE public endpoint 2019-2024<br/>e·sios from 2025<br/>5-min MW by technology] --> H[UTC hours<br/>overlaps removed, DST-safe]
  E[ERA5 via Open-Meteo<br/>100 m wind, radiation] --> F
  H --> U{thermal above its<br/>year-season floor<br/>plus a margin?}
  U -- yes: unconstrained --> F[fit per year:<br/>wind power curve,<br/>PV performance ratio]
  F --> P[potential wind + PV]
  P --> C[curtailment =<br/>potential minus observed<br/>on constrained hours]
  H --> C
  C --> B[range: envelope over<br/>margins and fit quantiles]
  O[e·sios 2202<br/>official monthly MWh] --> K[calibrated: hourly shape<br/>scaled to monthly totals,<br/>capped at headroom]
  B --> K
```

- **Data.** Days are routed by date: the headline config reads e·sios from 2025-01-01;
  the context config reads the public visiona endpoint for 2019 to 2024. e·sios values are moved one hour later to correct their clock.
  The visiona service publishes each day as 5-minute average power from
  20:00 the day before to 02:00 the day after. Overlapping instants keep the record from
  their own local day. The autumn repeated hour is written `1A`/`1B`; both map to
  distinct UTC hours, and the spring gap is rejected as invalid. Hours with less than
  80 % of their samples are dropped.
- **Unconstrained hours.** The thermal floor is the 5 % quantile of hourly thermal
  output in each year and season. When thermal runs at least a margin above it, the
  operator could have backed thermal off instead of curtailing, so observed renewable
  output is taken as uncurtailed. Margins 20, 40 and 80 MW are swept; 40 MW is central.
  These values are my assumptions.
- **Potential output.** On unconstrained hours of each year I fit a binned,
  non-decreasing capacity factor against ERA5 100 m wind speed and a PV capacity factor
  per kW/m2 of radiation, at the 25 %, 50 % and 75 % quantiles. Capacity is a 90-day
  rolling 99.5 % quantile of observed output, because no island-level capacity table
  covers every year (see `docs/decisions.md`).
- **Curtailment** is potential minus observed per technology, floored at zero, on the
  remaining hours, and zero by construction on unconstrained hours. The range is the
  hourly envelope over the nine variants.
- **Calibration.** Each Canary-local month of the central series is multiplied by one
  factor so its total equals e·sios indicator 2202. Each hour is capped at its headroom,
  the rolling-peak wind plus PV capacity minus observed wind plus PV output. Hours over
  the cap are held at it and the rest of the month's total is spread again over the
  other hours by the same shape, repeated until no hour is over (water filling). Energy
  that fits under no cap is reported per month as a residual. Where the central shape
  would need a factor above 10, the high bound gives the shape instead (September and
  October 2025).
- **Replaceable.** Downstream code reads curtailment through a `CurtailmentSource`
  interface; an official hourly series loads through `RecordedCurtailment` without
  other changes. `HourlyConditions` pairs the band with demand, thermal output and the
  thermal floor for each hour, which is what a dispatch policy will consume.

Design choices, sources and evidence are in [docs/decisions.md](docs/decisions.md).

## How this differs from existing work

Red Eléctrica's 2021 projection for Salto de Chira and the ULPGC studies
([Lozano Medina et al. 2025](https://doi.org/10.3390/su17020435);
[Lozano Medina et al. 2024](https://doi.org/10.1016/j.renene.2024.121128)) are forward
scenarios with a larger renewable fleet, annual balances or representative days, and no
published code. This repository works on the island's continuous observed dispatch, with
code and a data sample anyone can rerun, and carries the curtailment uncertainty as a
range. [Briongos et al. (2023)](https://doi.org/10.3390/su152316185) used the same REE
service to simulate pumped storage on El Hierro, with rule-based dispatch.

## Limitations

- REE's demand excludes behind-the-meter PV, so shares refer to demand seen by REE.
- ERA5 is a 0.25° grid over a mountainous island. I average two cells covering the
  east and south-east coast where most wind farms stand, with equal weights. Hold-out
  hourly nRMSE for 2025 is 0.17 for wind and 0.14 for PV
  (`results/curtailment_2025_esios/fit_diagnostics.csv`).
- On held-out unconstrained hours the model would report 15.3 MW of spurious
  curtailment on average: model noise that the zero floor turns into a positive bias on
  constrained hours.
- The calibrated series is pinned to official energy per month, not per hour. Before
  the cap, observed output plus calibrated curtailment exceeded the rolling-peak
  capacity in up to 8.8 % of a month's hours (17.8 GWh in 2025; `calibration_plausibility.csv`
  at commit 1f3963c). The cap removes that
  excess but cannot say which hours really carried it, and it depends on a capacity
  that is itself estimated.
- The guard factor of 10 is my assumption. It changes how much of 2025 fits
  (`results/official_2025/guard_sensitivity.csv`):

  | Guard | Months on the high shape | Calibrated GWh | Not placed GWh | Hours capped | Hours with curtailment |
  |---|---:|---:|---:|---:|---:|
  | 5 | 4 | 214.9 | 0.0 | 405 | 2,472 |
  | 10 (used) | 2 | 214.4 | 0.5 | 491 | 2,239 |
  | 20 | 2 | 214.4 | 0.5 | 491 | 2,239 |
  | none | 0 | 178.1 | 36.8 | 428 | 1,851 |

  Without a guard, September and October keep a near-zero central shape and 36.8 GWh
  fits nowhere. At 5, January and February also switch to the high shape and every
  month fits. Between 10 and 20 nothing changes.
- Official monthly curtailment starts in January 2025. For 2019 to 2024 only the raw
  estimate exists; it recovers about a quarter of the official 2025 total, so I report
  those years as lower bounds and do not extrapolate the calibration to them.
- The committed 2025 results lack the first local hour of each month (see Reproducing);
  8,733 of 8,760 hours remain.
- PV in the feed runs 8.6 % above the Anuario's 2023 grid-injected PV; diesel and gas
  turbines run about 10 % above, with standard errors of 9 % to 22 % of the reference.

## What did not work

The thermal-margin criterion recovers 26 % of official 2025 curtailment (central), and
87 % at its high bound. I expected a rule keeping synchronous units online to explain
this, by holding thermal output above the floor while wind is curtailed. The official
monthly data partly support that and partly do not
(`results/official_2025/security_rule_diagnostics.csv`, `docs/decisions.md` section 15):

- In September and October, official curtailment was 23.8 and 14.0 GWh. On the hours my
  criterion marks as possibly curtailed, capacity minus observed output adds up to only
  0.7 and 1.0 GWh. Most of that curtailment therefore fell on hours the criterion called
  free. In those months thermal output sat 67 to 69 MW above a seasonal floor that
  November's low output had set.
- A monthly floor fixes those two months but lifts the annual central estimate only from
  57 to 67 GWh.
- Only 0.3 % of official curtailment is booked as technical restrictions; the rest is
  "balance".
- Across the 12 months, rank correlations between official curtailment and my
  constraint diagnostics are 0.18 or lower. That is far from significant with 12 points.

Monthly totals cannot say which hours were curtailed or why thermal output was held up.
The hypothesis stays open. The capped calibrated series replaces the raw estimate until
hourly curtailment or unit-level data exist.

## Data sources and attribution

- Source: Red Eléctrica (REE), demanda.ree.es Canary real-time demand and generation,
  Gran Canaria system (GCANARIA5M), retrieved 2026-12-15. Academic, non-commercial use
  with attribution, per REE's legal notice.
- Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), with Copernicus
  Climate Change Service ERA5 information.
- Anuario Energético de Canarias 2023, Gobierno de Canarias; REE, *El sistema eléctrico
  en las Islas Canarias 2025*.
- Source: Red Eléctrica (REE), e·sios, real-time indicators 1740 and 1743 to 1749 and
  monthly indicators 2200 to 2202 for Gran Canaria (geo 8795), retrieved 2026-12-15.
  `results/official_erni/ATTRIBUTION.md` covers the committed monthly values, January
  2025 to October 2026.
- The e·sios source needs a personal token: copy `.env.example` to `.env` and set
  `ESIOS_TOKEN`. The token is sent only as a request header and redacted from logs and
  errors.

`data/sample/ATTRIBUTION.md` gives the licence terms of the committed sample. The MIT
licence covers the code only.

## References

- Hersbach, H. et al. (2020). The ERA5 global reanalysis. *Quarterly Journal of the
  Royal Meteorological Society* 146(730). doi:10.1002/qj.3803.
- Lozano Medina, J. C., León Zerpa, F. A., Pérez Báez, S. O., Sánchez Morales, C.,
  Mendieta Pino, C. A. (2025). A Study of Energy Production in Gran Canaria with a
  Pumped Hydroelectric Energy Storage Plant (PHES). *Sustainability* 17(2), 435.
  doi:10.3390/su17020435.
- Lozano Medina, J. C. et al. (2024). *Renewable Energy* 232, 121128.
  doi:10.1016/j.renene.2024.121128.
- Briongos, F., Platero Gaona, C. A., Sánchez-Fernández, J. A. (2023). Increasing Demand
  Covered by Renewable Energy in El Hierro Island. *Sustainability* 15(23), 16185.
  doi:10.3390/su152316185.
- Red Eléctrica (2021). [Salto de Chira pumped-storage hydroelectric power station
  receives a favourable environmental impact statement](https://www.ree.es/en/press-office/news/press-release/2021/08/salto-de-chira-pumped-storage-hydroelectric-power-station-receives-a-favourable-environmental-impact-statement).
- Gobierno de Canarias (2025). [Anuario Energético de Canarias 2023](https://www.gobiernodecanarias.org/energia/descargas/SDE/Portal/Publicaciones/AnuarioEnergeticodeCanarias-2023.pdf).

## Citation and licence

Cite with [CITATION.cff](CITATION.cff). Code under the [MIT licence](LICENSE).
