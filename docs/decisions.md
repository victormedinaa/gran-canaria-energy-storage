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

Consequence: visiona covers 2019-01-01 to 2025-12-10 and now serves only the context
years (section 16). The e·sios source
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

Accepted by the author on 2026-12-15. Superseded for the e·sios configs by section 19.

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
drops it; 8,733 of 8,760 hours remain). The cache key now carries a `lead2h` segment,
so those months are fetched again instead of being reused. Two 2026 months downloaded
with the new window are complete (June 8,640 samples, October 8,940 including the
repeated hour). In a manual check their PV-weighted mean time is 13.08 h and 12.80 h
UTC, against mid-month solar noon at 15.45° W of about 13.04 h and 12.79 h: the one-hour
correction still holds in 2026.

## 12. e·sios primary from 2025; agreement with the public endpoint

Choice: `data.sources` routes each local day to a source by date. The headline config
reads e·sios from 2025-01-01; the context config reads visiona for 2019 to 2024. `DateRoutedSource` is itself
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

Decided (author, 2026-12-15): REE's legal notice, section 5.1, is accepted as the terms
for the e·sios values. The monthly series from January 2025 to October 2026 is committed
in `results/official_erni/` with the same attribution.

## 14. Comparison with official curtailment, and calibration

Sampling: every 2025 day, from e·sios (`configs/esios_2025.yaml`), 8,733 hours.

| 2025 | GWh | Share of potential | Ratio to official |
|---|---:|---:|---:|
| Official e·sios total (2202) | 214.9 | 19.2 % | 1.00 |
| Press figure | 215.0 | 19.2 % | 1.00 |
| Raw estimate, low | 5.8 | 0.6 % | 0.03 |
| Raw estimate, central | 56.7 | 5.9 % | 0.26 |
| Raw estimate, high | 188.0 | 17.2 % | 0.87 |
| Calibrated, before the cap (commit 1f3963c) | 214.9 | 19.2 % | 1.00 |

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

Plausibility at commit 1f3963c: observed wind and PV plus calibrated curtailment
exceeded the rolling-peak capacity in 0 % to 8.8 % of hours per month, 17.8 GWh in the
year. Either the effective capacity understates installed capacity, which is expected
when curtailment caps the observed peaks, or the scaled shape is too concentrated.
Section 17 replaces this calibration with a capped one.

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

## 16. Headline period: January 2025 to October 2026

Context: official monthly curtailment for Gran Canaria (2202, geo 8795) exists from
January 2025 to October 2026, and the raw estimator recovers about a quarter of the
official 2025 total.

Options: a 2019 to 2025 headline with the raw estimate for early years; the same with
the 2025 calibration extrapolated backwards; or only the months with official totals.

Choice (author, 2026-12-15): the headline is January 2025 to October 2026, read from
e·sios 5-minute generation (`configs/headline.yaml`). 2019 to 2024 are context only
(`configs/context_2019_2024.yaml`), with the raw estimate labelled a lower bound and no
extrapolated calibration.

Consequence: every headline hour has an official monthly total behind it. Context years
cannot be compared with the headline on equal terms.

## 17. Capacity-aware calibration as the default input

Context: the uncapped calibration (section 14) put calibrated curtailment above the
hour's headroom in up to 8.8 % of a month's hours.

Choice: each hour is capped at its headroom, rolling-peak wind plus PV capacity minus
observed wind plus PV output, floored at 0 MW. Hours whose share exceeds the cap are
held at it and the rest of the month's total is spread again over the remaining hours
in proportion to the same shape, until none exceeds its cap (`fill_under_caps`). Energy
that fits under no cap is reported as a monthly residual and not placed. Property tests
check that no hour exceeds its cap, the total is kept when it fits, the residual equals
the excess when caps bind, and the series is unchanged when no cap binds.
`curtailment_input: official_calibrated` is the config default; smoke, sampled and
context configs use `raw_estimate` because they lack official data.

2025 (`results/official_2025/`): calibrated 214.4 GWh, residual 0.5 GWh (all in
January, where the central shape is non-zero on 54 hours and all reach the cap), 491
hours capped. With a monthly floor: 214.9 GWh, no residual, 535 hours capped.

Guard: the high shape replaces the central one when the central would need a factor
above 10. That value is assumed. `guard_sensitivity.csv` reports 5, 10, 20 and no
guard: 214.9, 214.4, 214.4 and 178.1 GWh placed, with 0.0, 0.5, 0.5 and 36.8 GWh
residual. Without a guard, September and October cannot be placed.

## 18. Reading of "Balance" in the official indicators

Balance (2201) holds 99.7 % of official 2025 curtailment and 99.8 % of January to
October 2026 (`results/official_erni/annual_mwh.csv`). REE's methodology note (e·sios
document 3254) does not define Balance or RTT; it says the energy is the difference
between actual output and the producible signal during reduction periods the operator
communicates, broken down by the reduction types of PO SENP 3.7. I have not read that
procedure. I read Balance as renewable energy in excess of what the system could absorb
and RTT as network or security restrictions; the README states this as my reading.

## 19. Official installed capacity for the headline period

Context: the rolling-peak capacity understates installed capacity when curtailment caps
the observed peaks, which shrinks the headroom that caps the calibration (section 17).

Sources checked: e·sios 1485 (wind) and 1486 (PV) installed capacity stop at "Islas
Canarias" (geo 19), monthly; REE's REData API has no island capacity widget; REE's 2025
Canary leaflet shows island capacity only as an unlabelled bar chart. The Anuario
Energético de Canarias 2024 (Gobierno de Canarias, PDF retrieved 2026-12-15, SHA-256
54a69102...d0f8) gives Gran Canaria at 31 December 2024:

- wind 295.2 MW (Tabla 143, PDF page 212; unchanged from 2023);
- PV nominal (inverter) power 191.9 MW grid-connected, of which 119.7 MW export all
  their output, 45.0 MW are self-consumption with surplus and 27.2 MW without (Tabla 154,
  PDF page 236).

Choice: wind 295.2 MW and PV 119.7 MW, the plants that export all their output. REE's
feed sees grid injection, and its hourly PV peaks at 119.4 MW in July 2025 (a manual
check of the hourly series), matching that
figure rather than 191.9 MW. No official island value exists for 2025 or 2026, so the
2024 values are carried forward (assumed) and raised to the running maximum of observed
output (`ObservedFloorCapacity`). That floor binds for PV from December 2025 (142.6 MW)
and reaches 179.1 MW in May 2026: plants were added after the table's date. Wind never
exceeds 258 MW, so the table value holds.

Consequence (`results/official_headline/calibration_factors.csv`): headline residual
0.6 GWh, all in May 2026 (604 MWh of 11,474, 5.3 %). With rolling-peak capacity it was
5.9 GWh (`calibration_factors.csv` at commit b74e89b): April 2026 1,649 MWh (20.5 %) and May 4,207 MWh (36.7 %), plus January 2025
537 MWh. April's residual disappears; May's falls from 36.7 % to 5.3 %. 2025 now fits
entirely. Hours at the cap fall from 491 to 78 in 2025.

## 20. No official sub-monthly curtailment for Gran Canaria

Searched the e·sios catalogue (2,079 indicators) for non-integrated renewable energy,
curtailment, reductions and the non-peninsular systems, and inspected candidates with
`gcstorage indicator-info`:

| Id | Name | Step and coverage for Gran Canaria |
|---|---|---|
| 2200, 2201, 2202 | Energía Renovable No Integrable ... RTT / Balance / Total SNP | monthly |
| 2276 | same as 2202 | monthly |
| 10488, 10489, 10490 | Porcentaje de energía renovable no integrable por RRTT SNP / Balance SNP / Total | labelled "Mes"; daily time stamps but one non-zero value per month |
| 10458 to 10462 | Porcentaje de ERNI por restricciones técnicas (RTT, RTD, PDBF) | peninsular |

The non-zero values of 10490 for Gran Canaria (57 % to 98 %) do not equal 2202 over
potential output (about 19 %); I have not found their definition. No hourly or daily
curtailment exists, so the hourly shape stays an estimate (section 21).

Other Gran Canaria indicators found on the way: 10356 "CO2 Asociado Generación T.Real
SNP" (5-minute) and 1742 "Demanda prevista territorios no peninsulares" (5-minute).
Neither is used; sections 23 and 24 give the reasons. REE's D+1 wind and PV forecasts
(1777, 1779) cover only the peninsula.

## 21. Interchangeable hourly shapes

Context: monthly totals pin the energy, not the hours.

Choice: three `HourlyShape` implementations calibrated with the same totals and caps,
each yielding a `CurtailmentSource` that passes the contract test: `central` (the
estimate, high bound where the guard trips), `high` (high bound), `neutral` (equal weight
on hours with thermal within 40 MW of its floor and wind plus PV at least the month's
median; hours near the floor if none). `calibration_shape` in the config picks the
default input; `central` is the default.

Consequence (`results/official_headline/shape_summary.csv`): placed 359.7, 360.3 and
325.0 GWh; the neutral shape leaves 35.4 GWh unplaced in September and October 2025,
where thermal output stayed well above its seasonal floor (section 15). Downstream
results are run under all three.

## 22. Storage model and the synchronous rule

Context: Salto de Chira is not operating, so every storage number is a counterfactual on
observed dispatch.

Choice: one reservoir inventory in MWh, empty at the start, with each leg at the square
root of the round-trip efficiency. Pumping is limited to calibrated curtailment;
generation to thermal output above its floor, and only in hours without curtailment
(when renewables are curtailed thermal is already at its floor). The plant's machines do
not count toward the synchronous floor in the headline (`above_floor`). Two labelled
variants relax that: `counts_toward_floor` lets the turbine displace all thermal output,
and `must_run_relaxed_30mw` and `_60mw` lower the floor. `check_dispatch` rejects any
schedule that breaks a rating, the inventory bounds or the energy balance.

Consequence (`results/chira/runs.csv`, central shape, 3.5 GWh, 0.75, greedy): of 359.1
GWh of curtailment available the plant pumps 290.9 GWh; 13.8 GWh exceeds the pump rating
and 54.4 GWh arrives with the reservoir full. Thermal output above the floor offers
1,496.9 GWh of room to generate. The reservoir size still matters: 3.2, 3.5 and 3.6 GWh
displace 214.2, 218.2 and 219.5 GWh.

## 23. Dispatch policies and the forecaster

Options: greedy surplus/deficit rule; a daily linear programme on forecasts; a
perfect-foresight linear programme as the upper bound. All three sit behind `Policy`.

REE publishes no day-ahead wind, PV or curtailment forecast for Gran Canaria. Its D+1
wind and PV forecasts (1777, 1779) cover the peninsula; the island demand forecast
(1742) has no documented issue time, so I cannot tell what was known at 00:00. The
rolling policy therefore plans each UTC day at 00:00 over 48 hours on a naive forecast
of its own limits: half persistence (the same UTC hour in the last 24 hours), half
climatology (the mean of the same hour over 28 days), from hours before the decision
only. A test replaces every future hour with nonsense and checks the decisions up to
that point do not change. Generation follows the plan; pumping takes all realised
curtailment the reservoir has room for, because a plan that pumps only forecast
curtailment left 119.8 GWh pumped against 273.0 GWh for this rule.

Consequence (`results/chira/runs.csv`): greedy and perfect foresight displace the same
energy in every grid point, by construction. Pumping and generating hours are disjoint
and the linear programme weighs every displaced MWh the same, so pumping all it can and
generating as early as it can is optimal for any data: generating earlier only frees
room for later pumping, and pumping more only adds stock for later generation.
`test_greedy_matches_perfect_foresight_when_hours_are_disjoint` checks it on random
limits. The programme has no CO2 term, so among equal-energy optima the solver's
tie-break decides which hours generate; the CO2 differences between greedy and perfect
foresight are that tie-break, not a gain from foresight.

The rolling plan delivers 204.7 GWh against 218.2 GWh for greedy at the central point, and
the cause is the forecast of room to generate (`gcstorage chira-forecasts`,
`results/chira/forecast_diagnostic.csv`). The same plan on the realised limits (an
oracle forecast) delivers 218.2 GWh, equal to greedy, so neither the objective nor the
accounting loses energy. Taking only the displaceable limit from the oracle gives 215.5
GWh, 80 % of the gap; taking only the absorbable limit gives 206.6 GWh. Generation is
executed as planned and clipped to the realised room, never raised above the plan, so
when the naive forecast underrates displaceable thermal output the plant generates less,
the reservoir stays fuller and 72.3 GWh of curtailment spills with it full, against
54.4 GWh for greedy.

## 24. CO2 factors

Options: e·sios 10356 (hourly CO2 of Gran Canaria's real-time generation); REData yearly
emissions and generation per technology for the Canary system.

10356 failed for whole months: five read timeouts, then HTTP 504 on hourly requests. I
use REData (`no-renovables-detalle-emisiones-CO2` over `estructura-generacion`, geo
8742, the Canary system), so the factors are Canary-wide averages per technology and
year, applied to Gran Canaria's hourly technology mix. Two valuations bracket which
units the turbine displaces: `pro_rata` (the hour's average) and `most_emitting_first`.
Both are average-emission factors, not marginal ones; part-load heat-rate effects are
not modelled. A retry of 10356 is logged as a pending run.

## 25. Storage and efficiency sweep

Energy: 3.2 GWh (REE press release, 30 July 2021), 3.5 GWh (MITECO, 28 March 2025) and
3.6 GWh (REE storage page), all with a 200 MW turbine; pump 220 MW from the REE storage
page. Round-trip efficiency 0.70, 0.75 and 0.80: Lozano Medina et al. (2025),
doi:10.3390/su17020435, state "a full-cycle efficiency of between 70% and 80%" for
Chira-Soria. Central values 3.5 GWh and 0.75.

Consequence: the uncertainty band of each result spans the three shapes and the nine
storage and efficiency pairs (`results/chira/headline_summary.csv`).

## 26. Desalination load: the 350 GWh figure and a bottom-up derivation

Context: Montesdeoca-Martínez and Velázquez-Medina (2023), *J. Mar. Sci. Eng.* 11(2),
353, doi:10.3390/jmse11020353 (opened 2026-12-15), write that desalination on Gran
Canaria consumes 350 GWh a year, "equivalent to 20% of the island's total energy
consumption", citing Borge-Diez, García-Moya, Cabrera-Santana and Rosales-Asensio (2021),
*Sci. Total Environ.* 764, 142878, doi:10.1016/j.scitotenv.2020.142878.

Check: I could not open the cited paper. ScienceDirect answered HTTP 403, the ULPGC
repository record served a bot-protection page, and the abstract listings I reached do
not mention the figure. So the origin of 350 GWh and its island scope remain unverified,
and I do not use it as an input.

Choice: derive the load bottom-up as daily water volume times specific energy (section
27 for the volumes). The island fleet gives 320.0, 334.4 and 348.9 GWh/yr at 3.76, 3.93
and 4.1 kWh/m3 (`results/desalination/fleets.csv`), so 350 GWh/yr sits just above
that range. Specific energy constant across load levels is an assumption.

Consequence: the island fleet draws 36.5 to 39.8 MW on average. Chira's turbine is
200 MW.

## 27. Desalination fleets and the plant inventory

Sources, all opened 2026-12-15:

- Plan Hidrológico de Gran Canaria, third cycle (2021-2027), *Propuesta de Proyecto de
  Plan*, Memoria, June 2021, CIAGC
  (<https://www.aguasgrancanaria.com/pdfs/Inundaciones/01-ES120_PH_PPP-Memoria.pdf>,
  672 pages; page numbers are the document's own "Pág. N de 672"). This is the proposal
  the plan approved by Decreto 370/2023 grew from. I could not find the approved Memoria
  online (BOC 2023/191 publishes only the normative annex), so Tabla 117 and the plant
  pages are cited from the proposal. MITECO's *Informe de seguimiento de Planes
  Hidrológicos y Recursos Hídricos 2023*, Apéndice 1.17, section 2.3.2, gives for the
  third-cycle plan 88.10 hm3/yr of desalinated water supplied and 101 hm3/yr of maximum
  capacity, against the proposal's 85.1 hm3 for 2019; I keep 85.1 and note the 3.5 %
  gap.
  - Tabla 117, p. 233, "Capacidad de producción de agua desalada para consumo humano.
    Fuente: CIAGC": 13 plants, 255,100 m3/day, 93.2 hm3/yr. Rows: La Aldea de San
    Nicolás 5,000; Gáldar-Agaete I 3,000; Gáldar-Agaete II 7,000; Maspalomas Las Burras
    34,000; Las Palmas III 77,600; Las Palmas I 36,000; Mancomunidad del Sureste 33,000;
    Puerto Rico 4,000; Arucas-Moya 15,000; Guía I 5,000; Guía II 5,000; Telde-Salinetas
    15,000; Telde (2ª fase) 16,000 m3/day.
  - pp. 181 to 189: Boca Barranco (Gáldar), Roque Prieto (Guía), Arucas-Moya and La Aldea
    are "gestionada por el CIAGC". The text gives Boca Barranco 10,000 m3/day plus 10,000
    for irrigation, Roque Prieto 5,000 plus 5,000, Arucas-Moya 10,000 and La Aldea 5,000;
    Tabla 117 gives 10,000, 10,000, 15,000 and 5,000 for the same sites, 40,000 m3/day
    in all.
  - p. 323: desalinated water by groundwater body in 2019, 8.9 + 3.7 + 24.9 + 7.4 + 16.5
    + 19.3 + 2.5 + 1.9 = 85.1 hm3 (my sum of the figure's labels). It covers all
    seawater desalination, public and private.
- A. Morales, Cabildo president, "La seguridad hídrica de Gran Canaria", elDiario.es,
  05-05-2025: the CIAGC "explota en la actualidad cuatro desalinizadoras de ósmosis
  inversa" producing "unos 43.000 metros cúbicos al día".
- A. Morales, antoniomoralesgc.com, 11-04-2022: island capacity 104 hm3/yr in 20 public
  and private complexes; 78.3 hm3/yr produced; CIAGC plants of 5,000 to 15,000 m3/day.

Choice: two fleets. `ciagc`: 43,000 m3/day, the council's own plants, the lever it
operates. `island`: 85.1 hm3/yr / 365 = 233,151 m3/day, every seawater plant. Each is
one aggregate shiftable load, not a set of plants.

Spare capacity, arithmetic on these sources, not results: island 1 - 78.3/104 = 0.25
(2022); 85.1 hm3 produced in 2019 against 93.2 hm3 of public-supply capacity, 0.09, a low
estimate because private plants are in the numerator only; CIAGC 43,000 m3/day produced
against 40,000 m3/day tabulated for urban supply, or 45,000 m3/day with the irrigation
capacity the plant pages add. The table is from 2021 and the production figure from 2025,
and they need not cover the same uses, so the sources cannot establish the council's
spare capacity. I sweep 0 to 0.25 and take 0.10
as the assumed central value.

## 28. Shiftable desalination load

Options: a mixed-integer model of trains with minimum up and down times; an aggregate
linear load.

Choice: an aggregate load per fleet. Each UTC day keeps its water volume, so the hourly
change of load from the baseline sums to zero over the day. Load stays within 0 and the
power limit, mean load over one minus the spare fraction. A product-water tank of `h`
hours of mean production absorbs the difference between production and an unchanged
consumption; it starts every 00:00 UTC at a fixed level and returns there. Half full
is the assumed central level; empty and full are swept (section 30). Load
rises only to take curtailment, and falls only where thermal output is above its floor
under Chira's headline rule (section 22). Each hour's change is split into curtailment
absorbed, thermal output reduced above the floor, thermal output added and curtailment
induced, so displacement counts only output above the floor and a policy that has to
return load with no room pays for it. `check_shift` rejects any schedule that breaks
the volume, power or tank limits.

Not modelled: minimum on and off times per train (no source found; the hourly step is
the only minimum, assumed), membrane and water-quality limits, part-load specific
energy, and hourly water demand. The UTC day is local midnight in winter and 01:00 in
summer.

Consequence: rescheduling is lossless, unlike pumped storage at 0.70 to 0.80 round-trip
efficiency. The binding limit is spare power: at the central point the island fleet has
4.2 MW of it, against 220 MW of pump.

## 29. Desalination policies

All three sit behind the same generic `Policy` protocol as Chira's and read the same
`DispatchLimits`. Greedy raises load on realised curtailment and lowers it on later
thermal room, never first. Perfect foresight solves one linear programme per day on
realised limits. Rolling plans each day at 00:00 UTC on the naive forecaster of section
23, built only from earlier hours; it takes all realised curtailment it has room for and
lowers load where the plan does, including ahead of forecast curtailment. Days are
independent because the volume and the tank close every day, so a 24-hour plan suffices.

Consequence (`results/desalination/headline_summary.csv`): rolling lowers load ahead of
forecast curtailment that does not come and must raise it again with thermal output:
24.8 GWh added at the central island point, against 38.9 GWh reduced. Its net
displacement (14.1 GWh) still sits between greedy (13.9) and perfect foresight (14.4).

## 30. Desalination sweeps and the tariff baseline

Swept: spare fraction 0, 0.025, 0.05, 0.10, 0.15, 0.20, 0.25 (section 27); tank 0, 6,
12, 24 h (assumed; Tabla 116 of the plan, p. 232, gives municipal distribution storage of
1,094,608 m3, about 5 days of urban supply, but no plant tank volumes); specific energy
3.76 kWh/m3 (EMALSA's Las Palmas III, "3,76 kWh/m³ actualmente", iAgua, 31-05-2024,
opened 2026-12-15) to 4.1 kWh/m3
(49,435 MWh over 33,000 m3/day for a year at the Sureste plant, arithmetic on
doi:10.3390/jmse11020353), with 3.93 as an assumed midpoint; tank level at 00:00 UTC
empty, half full and full, with half full assumed central. The tank level runs at
central specific energy, spare and tank size for every shape, and its spread enters the
grid band of `headline_summary.csv` (`start_min`, `start_max`). Island fleet, central
shape, perfect foresight: 13.87, 14.43 and 7.65 GWh displaced for empty, half and full;
the greedy rule displaces nothing with a full tank, because it never lowers load before
raising it.

Baseline profiles: flat, and tariff-shaped. BOE-A-2020-1066 art. 7 (consolidated text of
05-02-2025, opened 2026-12-15) sets the Canary seasons and the six-period calendar: on
weekdays the dearest period of every season runs 10:00 to 15:00 and 18:00 to 22:00
local time, 00:00 to 08:00 is period 6, and Saturdays, Sundays, holidays and 6 January
are period 6 all day. The tariff baseline runs those weekday hours at half the load of
the other hours (assumed ratio), keeps each day's volume, and holds the other hours at
the power limit when the volume needs it. At 10 % spare capacity that cap binds on weekdays,
so peak hours run at 0.73 of the other hours in effect. National holidays are not modelled.

The claim that the calendar moves desalination load away from the midday solar surplus
is my inference from two sources: the calendar above, and the one plant profile on
record. For the Sureste plant (doi:10.3390/jmse11020353, opened 2026-12-15) the paper
says "desalination plant energy demand falls during the day" (section 3.2) and that its
hourly profile shows "a strong correlation with the price of contracted energy" (section
2.6); it also describes the plant as running "under practically constant operating
conditions throughout the day" (section 1). No source states the inference itself. On
the calibrated curtailment (`results/desalination/curtailment_by_local_hour.csv`) it
holds on weekdays only: 10:00 to 15:00 local time holds 28.5 %, 31.0 % and 35.6 % of
curtailed energy under the central, high and neutral shapes, weekday 10:00 to 15:00
12.9 %, 18.5 % and 18.4 %, and the weekends, period 6 all day, the other 40 % to 55 % of
it. Weekday peak periods, 26.8 % of the hours, hold 13.4 %, 19.7 % and 21.9 %. Under the
tariff baseline the fleet runs on weekdays at its power limit outside the peak hours
whenever spare capacity is below 3/16, so it cannot raise load on off-peak curtailment,
night included, and it displaces less than the flat baseline.

## 31. Chira and desalination on the same curtailment

Choice: three orders at central fleet values with one policy family for both assets:
Chira first, desalination first, and one perfect-foresight linear programme over both
with shared rows `pump + raise <= curtailment` and `turbine + cut <= room`. The joint
programme is an upper bound only over schedules in which the load rises only on
curtailment and falls only on thermal room; both lexicographic orders are feasible for it.
A load cut at the floor whose induced curtailment Chira then pumps is physically possible
and excluded.

Accounting (`results/desalination/combined.csv`): net absorbed is Chira's pumping plus
the load's absorption less curtailment the load induced, and never exceeds the
curtailment available. When desalination runs after Chira, its absorption is split per
hour, pro rata, between curtailment above the 220 MW pump rating and the rest of what
Chira left.

Perfect-foresight orders are lexicographic (`lexicographic_order`). Chira's
perfect-foresight programme has many optima that displace the same energy, and they
leave the load different amounts of room. Solving the orders one after the other kept
whichever optimum HiGHS returned, so the result was a tie-break. Options: fix a
tie-break rule inside Chira's programme; or solve the joint programme twice with the
first asset's total held at its optimum, less one part per million and as many MWh, and
the second asset's total maximised. I chose the second because it answers the question
the order asks, and no tie-break rule has a physical meaning. A test with two equal
Chira optima, only one of which leaves room for the load, fails under the sequential
version. Greedy and rolling stay sequential: they have no optimum to hold.

Consequence, island fleet at central values: Chira first now displaces 219.80 GWh
(1.65 GWh by desalination), up 1.05 GWh from the sequential 218.75 GWh, and desalination
first 221.85 GWh, the joint optimum. Only the total is unique: the joint optimum splits
it 212.11 + 9.74 GWh and the desalination-first optimum 207.42 + 14.43 GWh, so Chira
gives up 0.75 to 0.84 GWh per GWh gained by the load. The remaining 2.05 GWh gap comes
from curtailment moved from Chira's pump to lossless shifting, which saves Chira's
round-trip loss on it.

## 32. What limits the curtailment Chira leaves

Question: once Chira runs, is the remaining curtailment limited by storage, by flexible
demand or by the thermal must-run floor?

Options: compare the levers by their gain in displaced energy on the same inputs; or
locate the residual spill against the floor hour by hour. I report both.
`gcstorage chira` writes `results/chira/residual_spill_by_floor_gap.csv`: Chira's
unpumped curtailment at the central point (headline rule, central shape, 3.5 GWh, 0.75,
perfect foresight) by the observed hour's thermal output minus its seasonal floor, in
bands at or below the floor, 0 to 30, 30 to 60 and over 60 MW. The bands match the two
must-run relaxation scenarios.

Consequence: 54.4 of the 68.2 GWh is spilled with the reservoir full, waiting for room
above the floor; 13.8 GWh exceeds the pump rating. 21.4 GWh arrives at or below the
floor and 54.5 GWh within 30 MW of it, partly by construction, since the calibration
places curtailment on hours near the floor. Reservoir size and floor room bind together
in those hours, so the files cannot rank storage against the floor. I report each
lever's gain at its own step size against 218.2 GWh for Chira alone: about 1.3 GWh per
extra 0.1 GWh of reservoir (214.2, 218.2 and 219.5 GWh at 3.2, 3.5 and 3.6 GWh), 3.7 GWh
for the island's desalination at 10 % spare, and 12.9, 21.4 and 32.3 GWh for the floor
scenarios, which are labelled scenarios because the rule is unpublished. Only the
comparison with flexible demand is a ranking: a 30 MW lower floor adds more than three
times what the desalination adds.

## 33. Desalination assumptions, decided

No source fixes these values. They are decided, not open, and every one is either swept
or stated as a limitation.

- Central values and their sweeps: spare capacity 0.10 (0 to 0.25), tank 12 h of mean
  production (0, 6, 12, 24 h), specific energy 3.93 kWh/m3 (3.76 to 4.1), tank half
  full at 00:00 UTC (empty and full), flat baseline (tariff-shaped), tariff peak ratio
  0.5 (not swept; 0.73 in effect at 10 % spare, section 30). Sections 27 to 30 give the
  sources for each range.
- No minimum on or off time per train; the hourly step is the only minimum. This is a
  limitation: with real trains each change of load would come in steps.
- The water balance closes over each UTC day. 00:00 UTC is local midnight only in
  winter (WET); in summer (WEST) the day runs from 01:00 local time.
- Curtailment shares are reported over all days, with the weekday midday share beside
  them (`results/desalination/curtailment_by_local_hour.csv`), because the tariff treats
  weekends as its cheapest period all day.

