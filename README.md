# gran-canaria-energy-storage

[![CI](https://github.com/victormedinaa/gran-canaria-energy-storage/actions/workflows/ci.yml/badge.svg)](https://github.com/victormedinaa/gran-canaria-energy-storage/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)

Hour-by-hour estimate of how much wind and solar energy the isolated Gran Canaria
power system throws away, built on Red Eléctrica's observed 5-minute dispatch and ERA5
weather, as the input to a counterfactual of the Salto de Chira pumped-storage plant.

## Question

Using observed data of the Gran Canaria electricity system from 2019 to 10 December 2025:

1. How much renewable energy does the island lose to curtailment? No public hourly
   series exists, so I estimate it from weather-driven potential output, always as a
   range, and check it against the one published annual figure (215 GWh in 2025).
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

**My 2025 curtailment estimate disagrees with the published figure.** Every fourth day of
2025, annualised:

| 2025 | Estimate, low | Central | High | Published |
|---|---:|---:|---:|---:|
| Curtailed wind + PV, GWh | 7 | 55 | 191 | 215 |
| Share of potential wind + PV | 0.8 % | 5.7 % | 17.3 % | 19.2 % |

The published figure (a report commissioned by the Cabildo, known only through press
coverage) lies above my whole range; the central estimate is 26 % of it. The seasonal
shape agrees: June has the highest central share (11.2 %), as the report states (about
25 % in June). Source: `results/curtailment_2025_sampled/`. Why I think the method
undercounts is under "What did not work".

| Counterfactual: Salto de Chira is not operating | 2023 | 2024 | 2025 |
|---|---:|---:|---:|
| Estimated curtailment 2019 to 2025, full series (GWh, range) | pending | pending | pending |
| Thermal displaced, CO2 avoided, by policy | pending | pending | pending |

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

# 2025 curtailment on every 4th day
uv run gcstorage download --config configs/sampled_2025.yaml --only weather
uv run gcstorage curtailment --config configs/sampled_2025.yaml

# Full 2019 to 2025 series (not run yet): about 2,540 daily requests, about 45 min
uv run gcstorage download --config configs/headline.yaml
uv run gcstorage curtailment --config configs/headline.yaml
```

`gcstorage last-day --good 2025-12-05 --bad 2025-12-15` confirms that the REE service's
last valid day is 2025-12-10; from 2025-12-11 it answers `curva GCANARIA5M no valida`.

## Method

```mermaid
flowchart LR
  R[REE visiona<br/>5-min MW by technology] --> H[UTC hours<br/>overlaps removed, DST-safe]
  E[ERA5 via Open-Meteo<br/>100 m wind, radiation] --> F
  H --> U{thermal above its<br/>year-season floor<br/>plus a margin?}
  U -- yes: unconstrained --> F[fit per year:<br/>wind power curve,<br/>PV performance ratio]
  F --> P[potential wind + PV]
  P --> C[curtailment =<br/>potential minus observed<br/>on constrained hours]
  H --> C
  C --> B[range: envelope over<br/>margins and fit quantiles]
```

- **Data.** REE's visiona service publishes each day as 5-minute average power from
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
  hourly nRMSE for 2025 is 0.14 for wind and 0.11 for PV (`fit_diagnostics.csv`).
- On held-out unconstrained hours the model would report 13.7 MW of spurious
  curtailment on average: model noise that the zero floor turns into a positive bias on
  constrained hours.
- 2025 ends on 10 December because the REE service stops there. Annualising assumes the
  missing hours curtail at the average rate; December's reported rate is under 5 %.
- Results on every fourth day carry sampling error that I have not propagated into the
  curtailment range.
- PV in the feed runs 8.6 % above the Anuario's 2023 grid-injected PV; diesel and gas
  turbines run about 10 % above, with standard errors of 9 % to 22 % of the reference.

## What did not work

The thermal-margin criterion recovers about a quarter of the 2025 published figure. My
hypothesis: the report attributes most 2025 curtailment to a requirement for synchronous
generation (only 7.9 of 215 GWh to thermal technical minima, per the press). Under such
a rule thermal output stays well above its low quantile while wind is held back, so
curtailed hours enter the calibration set and lower the fitted power curve. Testing this
needs an independent signal of constrained hours. e·sios publishes monthly curtailment
("energía renovable no integrable", indicators 2200 to 2202) for Gran Canaria from
January 2025; I have confirmed only that the series exists, and comparing against it is
the next step.

## Data sources and attribution

- Source: Red Eléctrica (REE), demanda.ree.es Canary real-time demand and generation,
  Gran Canaria system (GCANARIA5M), retrieved 2026-12-15. Academic, non-commercial use
  with attribution, per REE's legal notice.
- Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), with Copernicus
  Climate Change Service ERA5 information.
- Anuario Energético de Canarias 2023, Gobierno de Canarias; REE, *El sistema eléctrico
  en las Islas Canarias 2025*.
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
