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
December 2026. Since 2025-01-01 e·sios is the primary source (section 12).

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

## 5. Curtailment criterion (assumed parameters, swept; decided)

Context: no public hourly curtailment series. Observed wind and PV are post-curtailment.

Options: (a) residual against a potential fitted on all hours; (b) fit only on hours
judged unconstrained; (c) wait for an official series.

Choice: (b). Floor = 5 % quantile of hourly thermal output per year and season;
unconstrained = thermal at least a margin above it. Margins 20, 40 and 80 MW (central
40), fitting quantiles 0.25, 0.5 and 0.75 (central 0.5), wind-speed bins of 0.5 m/s with
at least 5 hours, PV fitted on hours with at least 100 W/m2. None of these values has a
published source; they are labelled assumed and swept. The author accepted this on
2026-12-15.

Consequence: the 2025 estimate (every fourth day) is 55 GWh central, 7 to 191 GWh range,
against 215 GWh published (section 8). The criterion probably misses curtailment caused
by a synchronous-generation requirement, which keeps thermal above the floor.

## 6. Installed capacity (rolling peak; decided)

Context: the estimate normalises output by capacity.

Sources found: Anuario 2023, Tabla 143 (p. 204), Gran Canaria wind at year end, MW:
2018 154.3, 2019 159.3, 2020 194.0, 2021 205.3, 2022 238.6, 2023 295.2. Tabla 155
(p. 229) gives PV including self-consumption (2023: 139.8 MW); grid-only PV is given for
2023 only (86.1 MW, Gráfico 195). The e·sios capacity indicators (1485, 1486) stop at
the Canary aggregate. No 2024 or 2025 island values found.

Choice: `observed_peak`, a centred 90-day rolling 99.5 % quantile of observed output.
`tabulated` is implemented for when a complete table exists.

Accepted by the author on 2026-12-15.

Consequence: within a year the capacity scale cancels between fit and potential, so the
choice only matters for growth within the year. If curtailment caps output for a whole
window, the effective capacity understates the installed one.

## 7. ERA5 sites (equal weights; decided)

Two ERA5 cells: `era5_east` (28.00, -15.40) and `era5_southeast` (27.75, -15.50),
averaged with equal weights for both wind and PV. Most Gran Canaria wind farms stand on
the east and south-east coast. Assumed; a per-farm weighting needs farm locations
(Anuario Tabla 144) and is not done. The author accepted equal weights on 2026-12-15.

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

## 11. e·sios Canary time stamps are one hour early

Context: on the 87 days both sources hold in 2025, e·sios and the public endpoint gave
the same energy per technology but a 5-minute correlation of only 0.92 for demand.

Evidence: demand correlation peaks at a shift of exactly 12 steps (one hour) in winter
(0.9998) and in summer (0.9990). Solar noon decides which clock is wrong: Gran Canaria
lies at 15.5° W, so PV should peak near 13:00 UTC. The PV energy-weighted mean hour is
12.93 h UTC in the public feed, 13.08 h for ERA5 radiation, and 11.92 h in e·sios. The
e·sios `datetime` field reads, for example, `2025-06-01T01:00:00.000+02:00`, consistent
with Canary wall time labelled with the Peninsular offset, which is always one hour
ahead.

Choice: `corrected_clock` moves every e·sios 5-minute Canary value one hour later, and
requests start two hours before the local month so the move leaves no gap. Official
monthly values are labelled by the wall clock of their `datetime` field, and hourly
data are grouped by Canary local month to match.

Consequence: the 2025 e·sios months were downloaded before the earlier request start,
so the first local hour of each month is missing from the cache (the 80 % coverage rule
drops it; 8,733 of 8,760 hours remain). A fresh download has no gap.

## 12. e·sios primary from 2025; agreement with the public endpoint

Choice: `data.sources` routes each local day to a source by date; the headline config
reads visiona for 2019 to 2024 and e·sios from 2025-01-01. `DateRoutedSource` is itself
a `GenerationSource`, so nothing downstream changed.

Cross-check (`gcstorage crosscheck`, `results/crosscheck/visiona_vs_esios_2025.csv`):
87 days in 2025 cached in both (every fourth day from 1 January plus 5 to 10 December),
24,943 shared 5-minute samples, after the clock correction.

| Technology | Mean MW, public | Mean MW, e·sios | Energy ratio | Mean abs. diff., MW | Correlation | Best lag |
|---|---:|---:|---:|---:|---:|---:|
| Demand | 392.29 | 392.24 | 0.9999 | 0.093 | 0.9997 | 0 |
| Diesel engines | 10.07 | 10.07 | 0.9999 | 0.002 | 1.0000 | 0 |
| Gas turbines | 6.53 | 6.56 | 1.0048 | 0.040 | 0.9984 | 0 |
| Combined cycle | 194.16 | 194.14 | 0.9999 | 0.105 | 0.9998 | 0 |
| Steam turbine | 65.45 | 65.45 | 1.0000 | 0.005 | 1.0000 | 0 |
| Wind | 80.71 | 80.66 | 0.9994 | 0.116 | 0.9996 | 0 |
| Solar PV | 23.10 | 23.09 | 0.9996 | 0.071 | 0.9994 | 0 |

Hydro is zero in both. Consequence: the two feeds are the same measurements; the unit
check of section 2 carries over to e·sios.

## 13. Official curtailment: e·sios indicators 2200, 2201, 2202

Metadata read from the API on 2026-12-15 (`description` is empty for all three):

| Id | Name | Short name | Magnitude | Granularity | Geos |
|---|---|---|---|---|---|
| 2200 | Energía Renovable No Integrable por restricciones técnicas en tiempo real RTT SNP | ERNI RRTT SNP | Energía | Mes | Canarias (8742), Baleares (8743), Gran Canaria (8795), Lanzarote y Fuerteventura (8796), Tenerife (8797), La Palma (8798), La Gomera (8799), El Hierro (8800) |
| 2201 | Energía Renovable No Integrable por restricciones técnicas en tiempo real Balance SNP | ERNI Balance SNP | Energía | Mes | same |
| 2202 | Energía Renovable No Integrable por restricciones técnicas en tiempo real Total SNP | ERNI Total SNP | Energía | Mes | same |

Indicator 2276 repeats 2202 with empty magnitude and granularity. Coverage for Gran
Canaria: January 2025 to October 2026 (22 months); Tenerife and La Gomera also appear
as "Tenerife - La Gomera" (8831) for four months. Values last updated
2026-05-07T09:04:15+02:00 for 2025.

Unit: the metadata gives the magnitude but no unit. The values are read as MWh: their
2025 sum for Gran Canaria is 214,936 (RTT 716, balance 214,220), against 215 GWh in the
press, and 214.9 / (903.3 + 214.9) = 19.22 % of potential wind and PV against 19.2 % in
the press, with 903.3 GWh the observed wind and PV in e·sios.

Terms: the e·sios terms page renders only with JavaScript and returned no text to a
plain request. REE's legal notice (section 5.1) allows content to be published in
academic content for information only and not for commercial purposes. The 36 monthly
values are committed in `results/official_2025/official_monthly_mwh.csv` with
`ATTRIBUTION.md`; the raw 5-minute e·sios responses stay in the ignored cache.

## 14. Comparison with official curtailment, and calibration

Sampling: every 2025 day, from e·sios (`configs/esios_2025.yaml`), 8,733 hours.

| 2025 | GWh | Share of potential | Ratio to official |
|---|---:|---:|---:|
| Official e·sios total (2202) | 214.9 | 19.2 % | 1.00 |
| Press figure | 215.0 | 19.2 % | 1.00 |
| Raw estimate, low | 5.8 | 0.6 % | 0.03 |
| Raw estimate, central | 56.7 | 5.9 % | 0.26 |
| Raw estimate, high | 188.0 | 17.2 % | 0.87 |
| Calibrated | 214.9 | 19.2 % | 1.00 |

The official total lies above the raw range for the year and in 9 of 12 months
(`monthly_comparison.csv`). With a monthly floor (section 15) the central estimate
rises to 66.9 GWh (0.31) and the range to 6.9 to 192.3 GWh; still outside.

Choice: calibrate. `MonthlyCalibratedCurtailment` keeps the estimate's hourly shape and
multiplies each Canary-local month by one factor so that the month, annualised to all
its hours, equals the official total. When the central shape would need a factor above
10 it is nearly zero and would load the month onto a few hours, so the high bound gives
the shape. 2025 factors: 1.4 to 6.8 on the central shape for ten months; September and
October use the high shape (1.85 and 2.45; on the central shape they would have been
316 and 121). It is a `CurtailmentSource` and passes the contract test. The calibrated
band has zero width: monthly totals pin the energy but not its hourly distribution.

Plausibility: observed wind and PV plus calibrated curtailment exceed the rolling-peak
capacity in 0 % to 8.8 % of hours per month, 17.8 GWh in the year
(`calibration_plausibility.csv`). Either the effective capacity understates installed
capacity, which is expected when curtailment caps the observed peaks, or the scaled
shape is too concentrated.

Finding about the method: before calibration the estimator recovers 26 % of official
curtailment; the high variant 87 %.

## 15. Testing the security-rule hypothesis

Hypothesis (section 8): a requirement to keep synchronous thermal units online holds
thermal output above the floor while wind is curtailed, so curtailed hours enter the
calibration set.

What the data support:

- Official curtailment is not booked as technical restrictions. RTT (2200) is 0.7 GWh of
  214.9 GWh (0.3 %); the rest is "balance" (2201). A security rule that limits how far
  thermal can fall would show up as balance curtailment, so this neither confirms nor
  rejects the hypothesis; it rules out network constraints booked as RTT as the cause.
- Official curtailment does fall on hours the criterion treats as uncurtailed. If all
  curtailment were on constrained hours, it could not exceed capacity minus observed
  output summed over them. With the seasonal floor this ceiling is 0.70 GWh in September
  and 0.97 GWh in October, against 23.8 and 14.0 GWh official
  (`security_rule_diagnostics.csv`). In those months thermal output on high-wind hours
  (median 224 and 227 MW) sat 67 and 69 MW above the seasonal floor (157 MW, set by
  November) and 22 and 18 MW above a monthly floor. 99 % and 97 % of high-wind hours were
  in the calibration set.
- The binding thermal minimum moves from month to month: the monthly 5 % quantile ranges
  from 145 MW (November, December) to 208 MW (October). A per-month floor
  (`configs/esios_2025_month_floor.yaml`) removes the September and October failure, but
  lifts the annual central estimate only from 57 to 67 GWh.

What they do not support: across the 12 months, Spearman correlations between official
curtailment and the criterion's diagnostics are weak: 0.16 for the fraction of hours
marked constrained, 0.16 for the fraction of high-wind hours in the calibration set,
0.18 for thermal headroom over the floor on high-wind hours, 0.15 over a monthly floor
(`security_rule_correlations.csv`). With 12 points, |rho| would need to exceed about
0.59 for p < 0.05. With a monthly floor the constrained-hours ceiling exceeds the
official total every month, so the remaining shortfall cannot be attributed to
calibration-set contamination from monthly data alone. Whether thermal is held up by a
synchronous-generation rule, by unit commitment, or by something else cannot be decided
without hourly curtailment or unit-level dispatch.
