# Design decisions

Each entry: context, options, choice, consequence. Sources were accessed on 2026-12-15
unless stated.

## 1. Primary data source: REE visiona, ending 2025-12-10

Context: hourly or finer demand and generation by technology for Gran Canaria. REData
(`apidatos.ree.es`) has no island-level geo_id (8742 is the Canary aggregate).

Options: REE visiona service (no credentials, undocumented); e·sios API (token).

Choice: visiona,
`https://demanda.ree.es/WSvisionaMovilesCanariasRest/resources/demandaGeneracionCanarias?curva=GCANARIA5M&fecha=YYYY-MM-DD`.
`gcstorage last-day --good 2025-12-05 --bad 2025-12-15` found 2025-12-10 as the last
valid day; 2025-12-11 onward returns `curva GCANARIA5M no valida`. Requests are paced at
one per second (observed latency 0.1 to 0.4 s), retried with exponential backoff on
429, 5xx and transport errors, and cached with a SHA-256 sidecar per file.

Consequence: the analysis window is 2019-01-01 to 2025-12-10. The e·sios source
(`EsiosSource`, same `GenerationSource` interface) can extend it; the catalogue lists
Gran Canaria (geo_id 8795) in real-time indicators 1740 (demand) and 1743 to 1749
(generation by technology), at 5-minute steps (10-minute in 2019) and still served for
December 2026. The e·sios source has unit tests against mocked HTTP only; it has not
been run against the live API through this code.

Licence: REE's legal notice (https://www.ree.es/en/legal-notice-privacy-policy,
section 5.1) allows academic, non-commercial use with REE named as source and the date
stated. Only one week is committed, with `data/sample/ATTRIBUTION.md`.

## 2. Units: visiona values are average power in MW

Context: the service states no units.

Evidence: every fourth day of 2023 (92 days), mean power times 8,760 h, against the
Anuario Energético de Canarias 2023 (Gobierno de Canarias, published 2025-04-20;
Tabla 62, p. 103, energy put into the grid by technology and island; Tabla 60, p. 99):

| GWh | Feed | Anuario | Ratio | Std. error |
|---|---:|---:|---:|---:|
| Total generation | 3,382.9 | 3,326 | 1.017 | 22.9 |
| Steam turbine | 610.0 | 612 | 0.997 | 17.5 |
| Diesel engines | 122.6 | 110 | 1.115 | 10.3 |
| Gas turbines | 42.9 | 39.2 | 1.095 | 8.5 |
| Combined cycle | 1,824.2 | 1,800 | 1.013 | 41.5 |
| Wind | 641.9 | 634 | 1.013 | 50.2 |
| Solar PV | 141.2 | 130 | 1.086 | 4.5 |

2025, every fourth day to 10 December (86 days): demand 3,434.5 GWh (std. error 25.3)
against 3,383.2 GWh, which is 37.6 % of the Canary demand of 8,998 GWh in REE's *El
sistema eléctrico en las Islas Canarias 2025* (pp. 1 and 2). Shares of generation:
wind 21.3 % (REE 19.9 %), PV 6.1 % (5.9 %), diesel 2.6 % (2.5 %), gas turbines 1.7 %
(1.6 %), steam 17.1 % (17.2 %), combined cycle 51.2 % (52.6 %).

Choice: treat every field as MW averaged over its 5-minute step; an hourly mean is then
energy in MWh. Tables: `results/reconcile/`.

Consequence: totals agree within 2 % for the large technologies. PV, diesel and gas
turbines run 9 % to 12 % high in 2023, at 2.5, 1.2 and 0.4 standard errors. A full-year
check without sampling is a pending run.

The five undocumented fields (`conb, turb, gnhd, efl, etlg`) and `hid` were zero in all
179 cached days (2023 and 2025 samples plus probes on 2019-01-01 and the 2024 DST days),
so the undocumented ones are dropped. `hid` is kept as a column.

## 3. Time stamps and DST

Context: visiona time stamps are Atlantic/Canary wall time. On the autumn change the
repeated hour appears as `1A` then `1B`; in spring the 01:00 hour is absent.

Choice: convert to UTC with `fold=0` for `A` and `fold=1` for `B`; reject wall times that
do not exist. Hourly values are UTC hours labelled by their start. ERA5 radiation, a
mean over the preceding hour in Open-Meteo, is shifted back one hour to the same
convention.

Consequence: the autumn day has 25 hourly values and the spring day 23, both tested.

## 4. Overlapping daily windows

Each day's response covers 20:00 the day before to about 02:00 the day after. When two
files hold the same instant, the record from the file whose local day contains it is
kept; disagreements above 0.5 MW are logged. Hours with under 80 % of samples are NaN.

## 5. Curtailment criterion (assumed parameters, swept)

Context: no public hourly curtailment series. Observed wind and PV are post-curtailment.

Options: (a) residual against a potential fitted on all hours; (b) fit only on hours
judged unconstrained; (c) wait for an official series.

Choice: (b). Floor = 5 % quantile of hourly thermal output per year and season;
unconstrained = thermal at least a margin above it. Margins 20, 40 and 80 MW (central
40), fitting quantiles 0.25, 0.5 and 0.75 (central 0.5), wind-speed bins of 0.5 m/s with
at least 5 hours, PV fitted on hours with at least 100 W/m2. None of these values has a
published source; they are labelled assumed and swept.

Consequence: the 2025 estimate (every fourth day) is 55 GWh central, 7 to 191 GWh range,
against 215 GWh published (section 8). The criterion probably misses curtailment caused
by a synchronous-generation requirement, which keeps thermal above the floor.

## 6. Installed capacity

Context: the estimate normalises output by capacity.

Sources found: Anuario 2023, Tabla 143 (p. 204), Gran Canaria wind at year end, MW:
2018 154.3, 2019 159.3, 2020 194.0, 2021 205.3, 2022 238.6, 2023 295.2. Tabla 155
(p. 229) gives PV including self-consumption (2023: 139.8 MW); grid-only PV is given for
2023 only (86.1 MW, Gráfico 195). The e·sios capacity indicators (1485, 1486) stop at
the Canary aggregate. No 2024 or 2025 island values found.

Choice: `observed_peak`, a centred 90-day rolling 99.5 % quantile of observed output.
`tabulated` is implemented for when a complete table exists.

Consequence: within a year the capacity scale cancels between fit and potential, so the
choice only matters for growth within the year. If curtailment caps output for a whole
window, the effective capacity understates the installed one.

## 7. ERA5 sites

Two ERA5 cells: `era5_east` (28.00, -15.40) and `era5_southeast` (27.75, -15.50),
averaged with equal weights for both wind and PV. Most Gran Canaria wind farms stand on
the east and south-east coast. Assumed; a per-farm weighting needs farm locations
(Anuario Tabla 144) and is not done.

## 8. Comparison with the published 2025 figure

The Cabildo-commissioned report on 2025 is not public; its figures come from Canarias7
(2026-09-28) and Energías Renovables (2026-09-18): 215 GWh, 19.2 % of producible
renewable energy, about 25 % in June, under 5 % in December. Covered energy is
annualised by hours in the year over hours covered; shares are compared unscaled.
Verdict on the every-fourth-day run: the published figure lies above the estimated
range.

## 9. Credentials

`ESIOS_TOKEN` comes from the environment (`.env` is git-ignored; `.env.example` is
committed). `SecretToken` redacts the value in `str`, `repr`, log lines and exception
messages; a test checks that a forced failure leaks the token nowhere.

## 10. One interface for later policies

Context: two later policies, pumped storage and rescheduling of desalination load, will
both consume the curtailment estimate.

Choice: `HourlyConditions` carries, per UTC hour, the curtailment band, demand, thermal
output and the estimated thermal floor, built from any `CurtailmentSource`. The hourly
output file `curtailment_hourly.csv.gz` holds the same columns. A desalination fleet
input will be a separate source beside `GenerationSource`; nothing in the current layer
assumes generation is the only input.
