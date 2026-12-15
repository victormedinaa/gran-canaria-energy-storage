# gran-canaria-energy-storage

[![CI](https://github.com/victormedinaa/gran-canaria-energy-storage/actions/workflows/ci.yml/badge.svg)](https://github.com/victormedinaa/gran-canaria-energy-storage/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)

Hour-by-hour estimate of how much wind and solar energy the isolated Gran Canaria
power system throws away, built on Red Eléctrica's observed 5-minute dispatch and ERA5
weather, and two uses for it on the same inputs: rescheduling the island's desalination
plants, the lever the Cabildo controls, and the Salto de Chira pumped-storage plant,
which it does not.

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
   operating policies? Salto de Chira is not operating, so every storage number is a
   counterfactual on observed data.
3. How much of the same curtailment could the island's seawater desalination plants have
   absorbed by moving production within each day, inside their spare capacity and
   product-water storage, and what thermal energy would that have displaced, next to
   Chira and together with it? Down to which spare capacity does the benefit survive?
   No plant's hourly load or tank is public, so this is a scenario study with every
   fleet parameter swept.

The Consejo Insular de Aguas, an autonomous body of the Cabildo, runs four desalination
plants and plans the rest; Red Eléctrica builds and will operate Chira. So the last
question sets the lever the Cabildo controls against storage it does not. All three are
answered below for the headline period.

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

**Official curtailment is 214.9 GWh in 2025 (19.2 % of potential wind and PV) and
145.4 GWh from January to October 2026; my weather-driven estimate finds about a third
of it.** REE's e·sios indicator 2202 gives monthly curtailment for Gran Canaria; the 2025
total matches the 215 GWh and 19.2 % reported in the press. The estimate runs on every
hour of the headline period read from e·sios, with official installed capacity:

| Wind + PV | 2025, GWh | Ratio to official | Jan to Oct 2026, GWh | Ratio to official |
|---|---:|---:|---:|---:|
| Official, e·sios 2202 | 214.9 | 1.00 | 145.4 | 1.00 |
| Raw estimate, central | 59.8 | 0.28 | 51.6 | 0.35 |
| Raw estimate, range | 5.4 to 187.3 | 0.02 to 0.87 | 7.4 to 167.9 | 0.05 to 1.15 |
| Calibrated under capacity caps, central shape | 214.9 | 1.00 | 144.8 | 0.996 |
| Official energy no hour had room for | 0.0 | 0.00 | 0.6 | 0.004 |

The official total lies above the estimated range in 8 of the 12 months of 2025. The
calibrated series keeps an hourly shape and rescales each month to the official total,
with one constraint: no hour may exceed installed wind plus PV capacity minus observed
output. Capacity is Gran Canaria at the end of 2024 in the Anuario Energético de
Canarias 2024: 295.2 MW wind (Tabla 143) and 119.7 MWn PV (Tabla 154). The PV value is
export-only: 119.7 of the 191.9 MWn grid-connected, the plants that export all their
output, because REE's feed sees grid injection. Both values are carried forward and
raised to the highest output observed so far. Observed PV first exceeds the table in
December 2025 (142.6 MW) and reaches 179.1 MW in May 2026, 50 % above the table's
119.7 MW; wind peaks at 258.1 MW (August 2025), below its 295.2 MW
(`results/official_headline/capacity_monthly.csv`). The carry-forward is my assumption,
because no island figure is published for 2025 or 2026.
An hour that would exceed its cap is held there and its excess moves to the month's
other hours in proportion to the shape. Over the headline period 200 hours sit at the
cap. May 2026 leaves 0.6 of 11.5 GWh (5.3 %) unplaced, and the cause is the shape, not
capacity: the central shape has curtailment in only 38 hours of that month and all 38
are capped, while the high-bound shape places the whole month with no hour capped. The
guard compares official curtailment with the shape's monthly total before caps (6.7
times in May 2026, under 10), so May keeps the central shape, and I report the 0.6 GWh
as a residual instead of moving it to hours the shape gives zero. The `factor` column of
`calibration_factors.csv` is a different quantity: the level applied to the hours left
uncapped after water filling. April 2026 shows 13.99 against a pre-cap ratio of 5.5
because 22 of its 28 curtailed hours are capped; May 2026 has no uncapped hour and no
factor. Source: `results/official_headline/` (`annual_comparison.csv`,
`calibration_factors.csv`, `shape_summary.csv`) and `results/official_2025/`.

Monthly totals cannot say which hours carried the energy, so I calibrate three
interchangeable hourly shapes to the same totals and caps
(`results/official_headline/shape_summary.csv`):

| Shape | Placed, GWh | Not placed, GWh | Hours with curtailment | Hours capped |
|---|---:|---:|---:|---:|
| Central estimate (high bound in months it cannot carry) | 359.7 | 0.6 | 3,593 | 200 |
| High bound | 360.3 | 0.0 | 7,009 | 8 |
| Neutral: high-renewable hours with thermal at its floor | 325.0 | 35.4 | 3,083 | 103 |

The neutral shape uses no weather model. It cannot place 22.6 GWh in September and
12.7 GWh in October 2025, because in those months thermal output almost never sat near
its seasonal floor (see What did not work). The central shape is the default input.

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
| Calibrated hourly curtailment (GWh) | none, raw estimate only (lower bound) | 214.9 | 144.8 |
| Thermal displaced, CO2 avoided, by policy | not in scope | 22 months together, below | 22 months together, below |

## Salto de Chira, counterfactual

**Counterfactual: Salto de Chira is not operating.** Over January 2025 to October 2026, a
3.5 GWh plant at 75 % round-trip efficiency, run on the calibrated curtailment, would
have displaced about 218 GWh of thermal generation with simple rules and 205 GWh with a
plan made on naive forecasts. Of the 359.1 GWh of curtailment available it pumps
290.9 GWh; 13.8 GWh exceeds the 220 MW pump rating and 54.4 GWh arrives with the
reservoir full.

Totals over the 22 months, headline rule (the plant does not count toward the
synchronous floor). Central value: central shape, 3.5 GWh, 0.75. Range: all three
hourly shapes, 3.2 to 3.6 GWh and 0.70 to 0.80
(`results/chira/headline_summary.csv`):

| Counterfactual | Greedy rule | Rolling day-ahead plan | Perfect foresight |
|---|---:|---:|---:|
| Curtailed energy absorbed, GWh | 290.9 (280.6 to 310.1) | 273.0 (259.9 to 280.9) | 290.9 (280.6 to 310.1) |
| Thermal energy displaced, GWh | 218.2 (201.9 to 240.0) | 204.7 (190.1 to 217.6) | 218.2 (201.9 to 240.0) |
| CO2 avoided, kt, Canary-wide factors, pro rata | 149.4 (138.2 to 164.1) | 140.9 (130.7 to 149.5) | 149.7 (138.6 to 164.8) |
| CO2 avoided, kt, most-emitting unit first | 182.1 (169.1 to 194.2) | 178.4 (164.3 to 189.9) | 182.5 (170.0 to 196.0) |
| Equivalent full cycles | 72.0 (67.9 to 81.8) | 67.5 (64.9 to 74.2) | 72.0 (67.9 to 81.8) |
| Losses, GWh | 72.7 (56.1 to 93.0) | 68.2 (52.0 to 84.3) | 72.7 (56.1 to 93.0) |

Energy balance at the central value, GWh over the 22 months (total rows of
`results/chira/runs.csv`; ranges in `headline_summary.csv`):

| Counterfactual | Greedy rule | Rolling day-ahead plan | Perfect foresight |
|---|---:|---:|---:|
| Curtailment available | 359.1 | 359.1 | 359.1 |
| Spilled above the 220 MW pump rating | 13.8 | 13.8 | 13.8 |
| Spilled within the rating: reservoir full, or not pumped by the linear programme | 54.4 | 72.3 | 54.4 |
| Pumped | 290.9 | 273.0 | 290.9 |
| Delivered, equal to thermal displaced | 218.2 | 204.7 | 218.2 |
| Losses | 72.7 | 68.2 | 72.7 |
| Stored at the end | 0.0 | 0.0 | 0.0 |
| Thermal energy above the floor, displaceable | 1,496.9 | 1,496.9 | 1,496.9 |

Available equals pumped plus both spills, and pumped equals delivered plus losses plus
the final stock, to the 0.0001 GWh rounding of the file. Available is 359.1 GWh rather
than the 359.7 GWh placed, because each month's placed total is scaled up for the few
hours without data.

The greedy rule equals perfect foresight in displaced energy in every one of the 30
grid points where both run (`results/chira/runs.csv`). That holds by construction, not
because of these data: pumping and generating never share an hour, and the linear
programme values every displaced MWh the same, so pumping all it can and generating as
early as it can is already optimal (`docs/decisions.md` section 23). The programme has
no CO2 term. Among schedules that displace the same energy the solver's tie-break picks
one, so the small CO2 differences between the greedy and perfect-foresight columns are
not a gain from foresight, and the perfect-foresight column is not an upper bound on CO2
avoided. The rolling
plan reaches 89 % to 96 % of perfect foresight. Its shortfall comes from under-forecast
room to generate: on realised limits the same plan delivers 218.2 GWh, and with only the
displaceable limit realised 215.5 GWh (`gcstorage chira-forecasts`,
`results/chira/forecast_diagnostic.csv`; `docs/decisions.md` section 23). CO2 factors are Canary-wide per
technology and year from REData, applied to Gran Canaria's hourly thermal mix; the two
rows bracket which units the turbine replaces.

**The conclusions hold under all three hourly shapes.** At 3.5 GWh and 0.75:

| Displaced, GWh | Central shape | High-bound shape | Neutral shape |
|---|---:|---:|---:|
| Greedy rule | 218.2 | 227.3 | 216.4 |
| Rolling day-ahead plan | 204.7 | 203.1 | 206.2 |
| Perfect foresight | 218.2 | 227.3 | 216.4 |

The order perfect foresight = greedy > rolling holds in every shape. The neutral shape
places 35 GWh less curtailment yet changes the displaced energy by under 2 GWh; even on
the central shape the plant absorbs 290.9 of the 359.1 GWh available.

Labelled scenarios, central shape, 3.5 GWh, 0.75 (perfect foresight; greedy is equal in
energy):

| Scenario | Displaced, GWh | CO2 avoided pro rata, kt |
|---|---:|---:|
| Headline: plant outside the synchronous floor | 218.2 | 149.7 |
| Must-run floor lowered by 30 MW | 231.1 | 158.6 |
| Must-run floor lowered by 60 MW | 239.6 | 164.6 |
| Plant counts toward the synchronous floor | 250.4 | 172.2 |

Monthly rows for every run are in `results/chira/runs.csv`.

## Desalination rescheduling, scenario study

**Scenario study: no plant's hourly load, spare capacity or tank volume is public, so
every fleet parameter is swept.** On the same calibrated curtailment, the whole island's
seawater desalination, moving production within each day, would have displaced about
14 GWh of thermal generation over the 22 months at 10 % spare capacity under perfect
foresight (7.7 to 27.3 GWh across curtailment shapes, specific energies and the tank's
level at the daily reset), against 218 GWh for Chira. The benefit grows almost linearly
with spare capacity, reaches 38 GWh at 25 %, and is zero at zero spare capacity or with
no product-water tank.

I model two fleets, each as one aggregate load (`results/desalination/fleets.csv`;
sources in `docs/decisions.md` sections 26 and 27):

| Fleet | Water, m3/day | Source | Energy, GWh/yr at 3.76 to 4.1 kWh/m3 | Mean load, MW | Spare power at 10 %, MW |
|---|---:|---|---:|---:|---:|
| `ciagc`: the Consejo Insular de Aguas' four plants | 43,000 | Cabildo president, 2025 | 59.0 to 64.3 | 7.0 | 0.8 |
| `island`: all seawater desalination | 233,151 | Plan Hidrológico, 85.1 hm3 in 2019 | 320.0 to 348.9 | 38.2 | 4.2 |

The 350 GWh/yr often quoted for the island (Montesdeoca-Martínez and Velázquez-Medina
2023, citing Borge-Diez et al. 2021) sits just above this range. I could not open the
cited paper to check its origin or island scope, so I derive the load from volume times
specific energy instead.

Totals over the 22 months at central values: central shape, 3.93 kWh/m3, 10 % spare
capacity, a 12-hour tank half full at 00:00 UTC, flat baseline. Range: three hourly
shapes times three specific energies, and three hourly shapes times three tank levels at
00:00 UTC (`results/desalination/headline_summary.csv`, `grid_min` and `grid_max`):

| Scenario study | Greedy rule | Rolling day-ahead plan | Perfect foresight |
|---|---:|---:|---:|
| Island fleet: curtailment absorbed, GWh | 14.4 (0.00 to 28.6) | 14.6 (4.15 to 29.0) | 14.4 (7.65 to 27.3) |
| Island fleet: thermal displaced, GWh | 13.9 (0.00 to 25.9) | 14.1 (4.15 to 26.6) | 14.4 (7.65 to 27.3) |
| Island fleet: CO2 avoided, t, Canary-wide factors, pro rata | 9,458 (0 to 17,669) | 9,411 (2,603 to 17,987) | 9,906 (5,217 to 18,722) |
| Island fleet: CO2 avoided, t, most-emitting unit first | 12,607 (0 to 23,807) | 10,963 (1,855 to 23,052) | 13,102 (6,952 to 24,862) |
| Council plants: curtailment absorbed, GWh | 2.71 (0.00 to 5.43) | 2.75 (0.87 to 5.48) | 2.75 (1.52 to 5.26) |
| Council plants: thermal displaced, GWh | 2.64 (0.00 to 4.99) | 2.69 (0.87 to 5.07) | 2.75 (1.52 to 5.26) |
| Council plants: CO2 avoided, t, pro rata | 1,805 (0 to 3,404) | 1,777 (549 to 3,413) | 1,890 (1,038 to 3,610) |

Shifting load has no round-trip loss. Under perfect foresight every MWh absorbed
displaces one MWh of thermal output; Chira returns 0.75 MWh per MWh pumped at the central
efficiency. That is not enough to make up for size: at 10 % spare capacity the island
fleet can raise its load by 4.2 MW, while Chira's pump takes 220 MW.

Energy balance for the island fleet at central values, GWh (`headline_summary.csv`,
`central` column; months of UTC days in `runs.csv`):

| Scenario study | Greedy rule | Rolling day-ahead plan | Perfect foresight |
|---|---:|---:|---:|
| Curtailment available | 359.1 | 359.1 | 359.1 |
| Spilled above the fleet's spare power | 344.2 | 344.2 | 344.2 |
| Spilled within it: tank, end of day or policy | 0.46 | 0.27 | 0.45 |
| Absorbed | 14.42 | 14.61 | 14.43 |
| Thermal output reduced above its floor | 13.87 | 38.89 | 14.43 |
| Thermal output added to return load | 0.00 | 24.75 | 0.00 |
| Curtailment induced by a forced cut | 0.55 | 0.47 | 0.00 |
| Thermal displaced, net | 13.87 | 14.14 | 14.43 |
| Thermal energy above the floor, displaceable | 1,496.9 | 1,496.9 | 1,496.9 |

Available equals absorbed plus both spills, absorbed equals net displaced plus induced
curtailment, and net displaced equals reduced minus added, in every one of the 504 runs
and every month, to the 0.0001 GWh rounding of the file. Spare power is the binding
limit: 96 % of the curtailment arrives above it. The greedy rule cannot see whether
thermal room will come after it raises load, so on some days it has to cut load where
thermal output is already at its floor, which curtails renewables again (0.55 GWh). The
rolling plan lowers load before forecast curtailment that then does not come and has to
raise it again with thermal output (24.8 GWh); the net effect still lands between greedy
and perfect foresight.

**Where the benefit disappears.** Thermal energy displaced under perfect foresight, flat
baseline, central shape and specific energy, 22 months
(`results/desalination/spare_sweep.csv`):

| Spare capacity | 0 | 2.5 % | 5 % | 10 % | 15 % | 20 % | 25 % |
|---|---:|---:|---:|---:|---:|---:|---:|
| Island, 6 h tank, GWh | 0.00 | 3.49 | 7.06 | 14.43 | 22.07 | 28.97 | 36.00 |
| Island, 12 h or 24 h tank, GWh | 0.00 | 3.49 | 7.06 | 14.43 | 22.24 | 30.22 | 38.17 |
| Council plants, 12 h or 24 h tank, GWh | 0.00 | 0.65 | 1.32 | 2.75 | 4.28 | 5.89 | 7.53 |

With no tank every value is 0.00. The benefit falls in proportion to spare capacity and
only reaches zero at zero; it does not have a threshold below which it collapses. A
drought year in which the plants run flat out removes it entirely. The tank's size
matters only above 10 % spare capacity, and 12 hours of production already hold
everything a day needs; the level it starts each day at matters at 10 % too (below). The
sources cannot establish the council plants' spare capacity. The 2021 proposal's table
lists 40,000 m3/day of urban-supply capacity at their four sites, its plant pages add
irrigation capacity for 45,000 m3/day in all, and the Cabildo reports 43,000 m3/day
produced in 2025; the table and the 2025 figure are four years apart and need not cover
the same uses (`docs/decisions.md` section 27).

![Figure 2: thermal energy displaced against spare-capacity fraction](docs/figures/desalination_spare_capacity.png)

**The tank level at the daily reset.** No source gives it. I assume half full at 00:00
UTC as the central value and sweep empty and full. Island fleet at central values,
central shape, flat baseline, thermal energy displaced in GWh
(`results/desalination/runs.csv`; `start_min` and `start_max` in
`headline_summary.csv`):

| Tank at 00:00 UTC | Empty | Half full, assumed | Full |
|---|---:|---:|---:|
| Greedy rule | 13.87 | 13.87 | 0.00 |
| Rolling day-ahead plan | 13.87 | 14.14 | 4.15 |
| Perfect foresight | 13.87 | 14.43 | 7.65 |

A full tank forces each day to lower load before it can raise it. The greedy rule never
lowers load first, so it displaces nothing. Under perfect foresight a full tank roughly
halves the benefit, because the curtailment that comes just after the reset finds the
load with no room to rise. An empty tank costs 0.56 GWh. This spread sets the lower end
of every range in the table above.

**The tariff calendar keeps desalination away from weekday midday curtailment, but a
large part of midday curtailment falls at weekends.** The Canary network-tariff calendar
(BOE-A-2020-1066 art. 7) makes 10:00 to 15:00 and 18:00 to 22:00 on weekdays the dearest
hours, and the one plant profile on record, for the 33,000 m3/day public plant in the
south-east, falls during the day and tracks the price of contracted energy
(Montesdeoca-Martínez and Velázquez-Medina 2023, sections 2.6 and 3.2,
[doi:10.3390/jmse11020353](https://doi.org/10.3390/jmse11020353)). The same paper also
says the plant runs at nearly constant conditions over the day (section 1), so this one
profile is weak evidence of how the plants shift load. From those two sources I inferred
that the tariff moves load away from the midday solar surplus. On weekdays it does, but
Saturdays and Sundays, two days in seven and the cheapest period all day, hold 40 % to
55 % of that surplus (`results/desalination/curtailment_by_local_hour.csv`): 10:00 to
15:00 local time holds 28.5 %, 31.0 % and 35.6 % of curtailed energy under the central,
high and neutral shapes, and weekdays 12.9 %, 18.5 % and 18.4 %. All weekday peak
periods together are 26.8 % of the hours and hold 13.4 %, 19.7 % and 21.9 %. Night
matters more under two of the shapes: 00:00 to 08:00 holds 48.7 % and 43.4 % of
curtailed energy under the central and high shapes and 20.9 % under the neutral one. A
tariff-shaped baseline, with weekday peak hours set at half the load of the others,
displaces less than a flat one under perfect foresight: 11.8 GWh (7.9 to 23.3) for the
island and 2.29 GWh for the council plants. At 10 % spare capacity the power limit caps
the other weekday hours, so peak hours run at 0.73 of them in effect and the fleet has
no spare power left in weekday off-peak hours, which include the night.

## The lever the Cabildo controls versus storage it does not

**Once Chira runs, most of the curtailment it leaves is spilled with the reservoir full,
waiting for room above the thermal must-run floor: 54.4 of the 68.2 GWh** at the central
point under perfect foresight; the other 13.8 GWh exceeds the pump rating. By the
observed hour, 21.4 GWh (31 %) of the 68.2 GWh arrives with thermal output at or below
its seasonal floor, 33.1 GWh (49 %) within 30 MW above it and 12.1 GWh (18 %) within 30
to 60 MW; 1.6 GWh (2 %) arrives with more room than that
(`results/chira/residual_spill_by_floor_gap.csv`). Part of that pattern is built in,
because the calibrated curtailment is placed on hours with thermal output near its
floor. The turbine can only empty the reservoir into thermal output above the floor, so
reservoir size and floor room bind together in those hours, and the files cannot say
which binds more. Each lever's gain at its own step size, on the same inputs
(`results/chira/runs.csv`, `results/desalination/combined.csv`):

| Beyond Chira alone (218.2 GWh displaced) | Displaced in all, GWh | Gain, GWh | Spilled with the reservoir full, GWh |
|---|---:|---:|---:|
| Reservoir 0.1 GWh larger: 3.6 GWh instead of 3.5 GWh | 219.5 | 1.3 | 52.7 |
| Island desalination, 10 % spare, one programme over both | 221.9 | 3.7 | |
| Scenario: must-run floor lowered by 30 MW | 231.1 | 12.9 | 37.2 |
| Scenario: must-run floor lowered by 60 MW | 239.6 | 21.4 | 25.9 |
| Scenario: Chira counts toward the synchronous floor | 250.4 | 32.3 | 11.4 |

The last three rows are scenarios, not options anyone has costed: REE does not publish
the synchronous rule, so a lower floor is a hypothesis about how the operator could run
the island, and the floor itself is my estimate (`docs/decisions.md` section 32). The
reservoir step is roughly linear across the swept sizes: 214.2, 218.2 and 219.5 GWh
displaced at 3.2, 3.5 and 3.6 GWh, about 1.3 GWh per extra 0.1 GWh, with reservoir-full
spill falling from 59.8 to 54.4 and 52.7 GWh. Within the model, a 30 MW lower floor adds
more than three times what the island's desalination at 10 % spare capacity adds.

**Counterfactual: Salto de Chira is not operating. Desalination: scenario study.** Run
after Chira, desalination absorbs little of what Chira spills, because both want the
same hours. Under perfect foresight each order is solved lexicographically: the first
asset is held at its own optimum to within one part per million and the second is then
maximised, so the split does not depend on how the solver breaks ties. Island fleet at central values, central shape, flat baseline, GWh
(`results/desalination/combined.csv`, `gcstorage desalination-combined`):

| Order | Policy | Chira displaced | Desalination displaced | Combined displaced |
|---|---|---:|---:|---:|
| Chira alone | perfect foresight | 218.16 | | 218.16 |
| Desalination alone | perfect foresight | | 14.43 | 14.43 |
| Chira, then desalination | perfect foresight | 218.16 | 1.65 | 219.80 |
| Desalination, then Chira | perfect foresight | 207.42 | 14.43 | 221.85 |
| One programme over both | perfect foresight | 212.11 | 9.74 | 221.85 |
| Chira, then desalination | greedy | 218.16 | 0.38 | 218.54 |
| Desalination, then Chira | greedy | 207.47 | 13.87 | 221.34 |
| Chira, then desalination | rolling | 204.75 | 1.91 | 206.66 |
| Desalination, then Chira | rolling | 194.35 | 14.14 | 208.49 |

Of the 68.2 GWh Chira leaves unpumped at the central point (13.8 GWh above its pump
rating and 54.4 GWh with the reservoir full or not pumped), desalination at 10 % spare
capacity absorbs 1.65 GWh under perfect foresight: 0.81 GWh of the first and 0.84 GWh of
the second, split per hour pro rata. The greedy rule absorbs 3.00 GWh but has to give
2.61 GWh back as induced curtailment, because Chira's turbine has already used the
thermal room in the hours after. The council's plants alone absorb 0.34 GWh of it.

The order matters by 2.05 GWh. Desalination first and one programme over both reach
the same 221.85 GWh, against 219.80 GWh with Chira first. Only that total is unique; its
split between the two assets is not. The joint optimum has Chira at 212.11 GWh and
desalination at 9.74 GWh, the desalination-first optimum 207.42 and 14.43 GWh. Against
Chira first, Chira gives up 6.05 or 10.74 GWh for 8.09 or 12.78 GWh more from
desalination, a ratio of 0.75 to 0.84 across these two equally good splits. The gain
comes from curtailment moved from Chira's pump to desalination, which shifts it without
the quarter of each MWh that Chira's round trip loses. My first version solved the orders sequentially and kept whatever Chira
optimum the solver returned. Among equal optima, that one left desalination 1.05 GWh
less room, which made the order effect look like 3.0 GWh. Over the three shapes and
both baselines, combined displacement spans 217.2 to 228.7 GWh with Chira first and
219.5 to 233.3 GWh with desalination first or jointly, under perfect foresight. With the
council's plants instead of the island fleet, desalination first or the joint programme
adds 0.72 GWh to Chira at the central point (218.88 GWh), and Chira first adds 0.34 GWh.

## Quickstart

```bash
git clone https://github.com/victormedinaa/gran-canaria-energy-storage
cd gran-canaria-energy-storage
uv sync
uv run gcstorage smoke
```

`smoke` runs offline on the committed week (local days 2024-06-01 to 2024-06-07): it
merges the 5-minute files into hours, fits the curtailment model on that week only,
then dispatches a 3.5 GWh plant on that week's raw estimate under the three policies and
reschedules both desalination fleets at central values. It writes `results/smoke/` (with
`headline.csv` and `desalination.csv`) and `docs/figures/smoke_curtailment.png` and
prints the three tables. It takes about 2 s on a laptop CPU. A week is too short to fit
the model well, so the printed numbers are a pipeline check and not a result.

![Smoke week](docs/figures/smoke_curtailment.png)

`uv run gcstorage --help` and `uv run gcstorage COMMAND --help` document every option.
A command that needs data missing from the cache stops and prints the download command.

## Reproducing the numbers

Requests are paced at one per second, cached on disk with a SHA-256 per file, and
resumable: rerunning a download skips cached days.

```bash
# Unit check, every 4th day: about 90 s of download per year, then seconds
uv run gcstorage download --start 2023-01-01 --end 2023-12-31 --stride 4 --only generation \
  --config configs/context_2019_2024.yaml
uv run gcstorage reconcile --year 2023 --stride 4 --config configs/context_2019_2024.yaml
uv run gcstorage download --start 2025-01-01 --end 2025-12-10 --stride 4 --only generation \
  --config configs/sampled_2025.yaml
uv run gcstorage reconcile --year 2025 --stride 4 --end 2025-12-10 \
  --config configs/sampled_2025.yaml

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

# Headline period, January 2025 to October 2026
# e·sios: 22 months x 8 indicators = 176 requests at about 4.2 s, about 12 min
uv run gcstorage download --only generation
uv run gcstorage download --only weather
uv run gcstorage curtailment
uv run gcstorage compare-official

# Context, 2019 to 2024, raw estimate only (not run yet)
# 2,192 days at 1 request/s, about 37 min, less for days already cached
uv run gcstorage download --config configs/context_2019_2024.yaml
uv run gcstorage curtailment --config configs/context_2019_2024.yaml

# Salto de Chira counterfactual on the headline period, after compare-official
# 90 dispatch runs and the residual-spill breakdown, about 2 min on a laptop CPU
uv run gcstorage download --only emission-factors
uv run gcstorage chira
# Rolling plan on oracle and split forecasts at the central point, about 1.5 min
uv run gcstorage chira-forecasts

# Desalination rescheduling, scenario study, on the same inputs as Chira
# 504 runs and Figure 2, about 3 min 20 s on a laptop CPU
uv run gcstorage desalination
# Chira and desalination in both orders and jointly, 84 pairs, 2 to 3 min
uv run gcstorage desalination-combined
```

e·sios months cached before the fetch window started two hours early lack their first
local hour; the cache key changed with the fix, so the download fetches them again.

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
  per kW/m2 of radiation, at the 25 %, 50 % and 75 % quantiles. Capacity is Gran
  Canaria's wind capacity and export-only PV capacity (119.7 of 191.9 MWn) at the end of
  2024 from the Anuario Energético de Canarias 2024, carried forward (assumed) and never
  below the highest output observed so far. The context configs keep a 90-day rolling 99.5 % quantile of observed output,
  because the Anuario's PV split is not available for every earlier year.
- **Curtailment** is potential minus observed per technology, floored at zero, on the
  remaining hours, and zero by construction on unconstrained hours. The range is the
  hourly envelope over the nine variants.
- **Calibration.** Each Canary-local month of an hourly shape is multiplied by one
  factor so its total equals e·sios indicator 2202. Each hour is capped at its headroom,
  wind plus PV capacity minus observed wind plus PV output. Hours over the cap are held
  at it and the rest of the month's total is spread again over the other hours by the
  same shape, repeated until no hour is over (water filling). Energy that fits under no
  cap is reported per month as a residual. Three shapes are interchangeable: the central
  estimate, which switches to the high bound where official curtailment exceeds 10 times
  its monthly total before caps (September and October 2025); the high bound; and a neutral shape with equal weight on
  hours whose thermal output is within 40 MW of its floor and whose wind plus PV output
  is at least the month's median.
- **Replaceable.** Downstream code reads curtailment through a `CurtailmentSource`
  interface; an official hourly series loads through `RecordedCurtailment` without
  other changes. `HourlyConditions` pairs the band with demand, thermal output and the
  thermal floor for each hour, which is what the dispatch policies consume.
- **Storage.** One reservoir inventory, empty at the start, each leg at the square root
  of the round-trip efficiency. The pump takes only calibrated curtailment; the turbine
  displaces only thermal output above its floor, in hours without curtailment. Three
  policies share one interface: a greedy rule (pump any surplus, generate whenever
  thermal can be displaced), a rolling plan (a 48-hour linear programme solved at 00:00
  UTC each day on a forecast built only from earlier hours, first 24 hours executed),
  and a perfect-foresight linear programme over the whole period. REE publishes no
  day-ahead wind, PV or curtailment forecast for Gran Canaria, so the rolling plan
  forecasts its limits as half yesterday's value and half the 28-day mean of the same
  hour.
- **Desalination.** Each fleet is one load with a baseline (flat, or lower in the weekday
  tariff-peak hours), a power limit of mean load over one minus the spare fraction, and
  a product-water tank of so many hours of mean production that starts each UTC day at a
  fixed level (half full central, empty and full swept). Each day keeps its water
  volume. Load rises only on curtailment and falls only where thermal output is above
  its floor; a change that cannot be matched (to close the day) is booked as thermal
  output added or curtailment induced, so displacement only counts output above the
  floor. The three policies are those of Chira on the same forecaster. Fleets reach the
  policies through a `DesalinationFleet` interface; `RecordedFleet` reads hourly metered
  load and limits, so the Consejo Insular de Aguas' plant data can replace the sweeps
  without changing policies or reports.

Design choices, sources and evidence are in [docs/decisions.md](docs/decisions.md).

## How this differs from existing work

Red Eléctrica's 2021 projection for Salto de Chira and the ULPGC studies
([Lozano Medina et al. 2025](https://doi.org/10.3390/su17020435);
[Lozano Medina et al. 2024](https://doi.org/10.1016/j.renene.2024.121128)) are forward
scenarios with a larger renewable fleet, annual balances or representative days, and no
published code. This repository works on the island's continuous observed dispatch, with
code and a data sample anyone can rerun, and carries the curtailment uncertainty as a
range. [Briongos et al. (2023)](https://doi.org/10.3390/su152316185) used the same REE
service to simulate pumped storage on El Hierro, with rule-based dispatch. The 2025
curtailment report commissioned by the Cabildo's energy council ([CIEGC, 18-09-2026](https://www.energiagrancanaria.com/2026/09/18/el-cabildo-presenta-alegaciones-y-pide-reglas-electricas-que-premien-las-retribuciones-al-almacenamiento-y-las-renovables/);
the report itself is not public) proposes hourly price signals for consumption but, as
reported, quantifies no demand-side absorption and does not mention desalination.
[Montesdeoca-Martínez and Velázquez-Medina (2023)](https://doi.org/10.3390/jmse11020353)
study one desalination plant's own supply; here the island's desalination is set against
the island's curtailment, hour by hour.

## Limitations

- REE's demand excludes behind-the-meter PV, so shares refer to demand seen by REE.
- ERA5 is a 0.25° grid over a mountainous island. I average two cells covering the
  east and south-east coast where most wind farms stand, with equal weights. Hold-out
  hourly nRMSE for 2025 is 0.13 for wind and 0.13 for PV
  (`results/curtailment_2025_esios/fit_diagnostics.csv`).
- On held-out unconstrained hours the model would report 15.0 MW of spurious
  curtailment on average: model noise that the zero floor turns into a positive bias on
  constrained hours.
- The calibrated series is pinned to official energy per month, not per hour. The cap
  keeps every hour physically possible but cannot say which hours really carried the
  energy; the three shapes bracket that choice. The cap also rests on capacity values
  carried forward from 2024.
- The guard factor of 10 is my assumption. It changes how much of 2025 fits
  (`results/official_2025/guard_sensitivity.csv`):

  | Guard | Months on the high shape | Calibrated GWh | Not placed GWh | Hours capped | Hours with curtailment |
  |---|---:|---:|---:|---:|---:|
  | 5 | 3 | 214.9 | 0.0 | 47 | 2,439 |
  | 10 (used) | 2 | 214.9 | 0.0 | 78 | 2,221 |
  | 20 | 2 | 214.9 | 0.0 | 78 | 2,221 |
  | none | 0 | 179.3 | 35.6 | 77 | 1,846 |

  Without a guard, September and October keep a near-zero central shape whose few
  hours all reach their cap, and 35.6 GWh stays unplaced. Between 10 and 20 nothing
  changes.
- Official monthly curtailment starts in January 2025. For 2019 to 2024 only the raw
  estimate exists; it recovers about a quarter of the official 2025 total, so I report
  those years as lower bounds and do not extrapolate the calibration to them.
- 8,745 of the 8,760 hours of 2025 have at least 80 % of their 5-minute samples.
- Storage results are counterfactual and rest on the calibrated hourly shape. The
  plant has no ramping limits, no minimum turbine load and no outages. The rolling plan
  decides at 00:00 UTC, which is local midnight only in winter (WET); in summer (WEST)
  it is 01:00 local time.
- CO2 factors are yearly Canary-wide averages per technology, not Gran Canaria's or
  marginal ones. e·sios 10356, Gran Canaria's real-time CO2, timed out for whole months.
- Desalination is a scenario study: one aggregate load per fleet, with spare capacity,
  tank size, specific energy and baseline swept, not measured. No minimum on or off time
  per train, no membrane or water-quality limit, no part-load efficiency and no hourly
  water demand are modelled. Each UTC day keeps its volume, which is local midnight only
  in winter. The tank returns to the same level at every 00:00 UTC reset, and under the
  central shape 49 % of the curtailed energy falls between 00:00 and 08:00 local time,
  just after it. The reset level therefore decides how much of that curtailment the load
  can take: from 7.65 GWh with a full tank to 14.43 GWh half full for the island under
  perfect foresight. A real tank carries its level across days, which this model cannot
  represent. The island volume is 2019 production from the plan's June 2021 proposal; I
  could not check the text approved by Decreto 370/2023, and MITECO's 2023 monitoring
  report gives 88.10 hm3/yr of desalinated supply for the third-cycle plan, 3.5 % more.
- PV in the feed runs 8.6 % above the Anuario's 2023 grid-injected PV; diesel and gas
  turbines run about 10 % above, with standard errors of 9 % to 22 % of the reference.

## Assumed values

No source gives these; each is my choice, and the ones marked swept have a range in the
results.

- Capacity for 2025 and 2026: the 2024 Anuario values carried forward, PV export-only,
  raised to the highest observed output.
- Thermal floor: the 5 % quantile of hourly thermal output per year and season.
  Unconstrained margin above it: 40 MW, swept over 20, 40 and 80 MW.
- Potential-output fit: quantiles 0.25, 0.5 and 0.75 (swept); wind bins of 0.5 m/s with
  at least 5 hours; PV fitted on hours with at least 100 W/m2; two ERA5 cells with equal
  weights; hours kept with at least 80 % of their 5-minute samples; hold-out on
  alternate days.
- Context years: capacity is the 90-day rolling 99.5 % quantile of observed output.
- Calibration guard: the central shape switches to the high bound where official
  curtailment exceeds 10 times its monthly total (2025 sensitivity: 5, 10, 20, none).
- Neutral shape: hours with thermal output within 40 MW of its floor and wind plus PV
  output at least the month's median, equal weights.
- Storage: empty at the start; no ramp limits, minimum turbine load or outages; the
  round-trip efficiency split equally between the two legs.
- Rolling policy: pumps all realised curtailment and plans only generation; decides at
  00:00 UTC over 48 hours; forecasts half persistence and half the 28-day mean of the
  same hour.
- CO2: yearly Canary-wide average factors per technology, not marginal and not Gran
  Canaria's; two dispatch orders bracket which units are displaced.
- Must-run scenarios: floor relaxations of 30 and 60 MW.
- Desalination: spare capacity 0 to 25 % with 10 % central (swept); tank 0, 6, 12 and 24 h
  of mean production with 12 h central (swept); specific energy 3.93 kWh/m3 as the
  midpoint of the sourced 3.76 to 4.1 (swept); tank half full at 00:00 UTC as the
  central value, with empty and full swept; tariff baseline with weekday peak hours at
  half the load of the other hours; national holidays ignored in the tariff calendar;
  specific energy constant across load levels; one aggregate load per fleet with no
  minimum on or off time per train beyond the hour; the water balance closed over each
  UTC day; the greedy rule raises load before it cuts it. `docs/decisions.md` section 33
  lists these as decided.

## What did not work

The thermal-margin criterion recovers 28 % of official 2025 curtailment (central), and
87 % at its high bound. I expected a rule keeping synchronous units online to explain
this, by holding thermal output above the floor while wind is curtailed. The official
monthly data partly support that and partly do not
(`results/official_2025/security_rule_diagnostics.csv`, `docs/decisions.md` section 15):

- In September and October, official curtailment was 23.8 and 14.0 GWh. On the hours my
  criterion marks as possibly curtailed, capacity minus observed output adds up to only
  1.2 GWh in each month. Most of that curtailment therefore fell on hours the criterion called
  free. In those months thermal output sat 67 to 69 MW above a seasonal floor that
  November's low output had set.
- A monthly floor fixes those two months but lifts the annual central estimate only from
  60 to 67 GWh.
- Only 0.3 % of official curtailment is booked as technical restrictions; the rest is
  "balance".
- A neutral hourly shape that puts official curtailment on high-renewable hours with
  thermal output near its seasonal floor cannot place 22.6 of 23.8 GWh in September and
  12.7 of 14.0 GWh in October 2025 (`results/official_headline/shape_summary.csv`): the
  same months, for the same reason.
- Across the 12 months, rank correlations between official curtailment and my
  constraint diagnostics (fraction of hours marked constrained, high-wind hours in the
  calibration set, thermal headroom over either floor) are 0.21 or lower. That is far from significant with 12 points.

A rolling plan that pumped only the curtailment it had forecast stored less than half of
what the committed rule stores, so the committed policy pumps on realised curtailment
and plans only generation. That variant came from a development run and is not kept as
a results file; `docs/decisions.md` section 23 gives its numbers.

A tariff-shaped desalination baseline was meant to show the current price signal pushing
load away from the midday solar surplus. It does so on weekdays, but weekday 10:00 to
15:00 holds only 12.9 % to 18.5 % of curtailed energy, against 28.5 % to 35.6 % for
those hours on all days, and the tariff baseline displaces less than a flat one (11.8
against 14.4 GWh for the island fleet), because it fills the weekday off-peak hours,
night included, up to the power limit
(`results/desalination/curtailment_by_local_hour.csv`).

The rolling desalination plan lowers load ahead of forecast curtailment and has to
raise it again with thermal output on 24.8 GWh when the curtailment does not come. A
better forecast would remove that churn; with this naive one the plan nets 14.1 GWh,
between greedy and perfect foresight.

Monthly totals cannot say which hours were curtailed or why thermal output was held up.
The hypothesis stays open. The capped calibrated series replaces the raw estimate until
hourly curtailment or unit-level data exist.

## Data sources and attribution

- Source: Red Eléctrica (REE), demanda.ree.es Canary real-time demand and generation,
  Gran Canaria system (GCANARIA5M), retrieved 2026-12-15. Academic, non-commercial use
  with attribution, per REE's legal notice.
- Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), with Copernicus
  Climate Change Service ERA5 information.
- Anuario Energético de Canarias 2023 and 2024, Gobierno de Canarias (2024 edition:
  Tablas 143 and 154, PDF retrieved 2026-12-15); REE, *El sistema eléctrico en las
  Islas Canarias 2025*.
- Source: Red Eléctrica (REE), e·sios, real-time indicators 1740 and 1743 to 1749 and
  monthly indicators 2200 to 2202 for Gran Canaria (geo 8795), retrieved 2026-12-15.
  `results/official_erni/ATTRIBUTION.md` covers the committed monthly values, January
  2025 to October 2026.
- The e·sios source needs a personal token: copy `.env.example` to `.env` and set
  `ESIOS_TOKEN`. The token is sent only as a request header and redacted from logs and
  errors.

- Plan Hidrológico de Gran Canaria, third cycle, Propuesta de Proyecto de Plan,
  Memoria, June 2021, Consejo Insular de Aguas de Gran Canaria: Tabla 117 (p. 233),
  plant descriptions (pp. 181 to 189), 2019 resources by water body (p. 323); PDF
  retrieved 2026-12-15.
- BOE-A-2020-1066, art. 7, consolidated text of 05-02-2025, for the Canary tariff
  periods; retrieved 2026-12-15.
- MITECO, Informe de seguimiento de Planes Hidrológicos y Recursos Hídricos 2023,
  Apéndice 1.17, Gran Canaria, section 2.3.2; retrieved 2026-12-15.
- EMALSA, iAgua, 31-05-2024: Las Palmas III at 3.76 kWh/m3; retrieved 2026-12-15.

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
- Red Eléctrica. [Energy storage: Salto de Chira](https://www.ree.es/en/ecological-transition/storage)
  (3.6 GWh, 200 MW turbine, 220 MW pump).
- MITECO (28 March 2025), press release on Salto de Chira (3.5 GWh, 200 MW).
- Montesdeoca-Martínez, F., Velázquez-Medina, S. (2023). Integration of a Geothermal
  Plant in a System with High Renewable Energy Penetration for Desalination Plant
  Self-Consumption. *Journal of Marine Science and Engineering* 11(2), 353.
  doi:10.3390/jmse11020353.
- Consejo Insular de Aguas de Gran Canaria (2021). [Plan Hidrológico de Gran Canaria,
  tercer ciclo, Propuesta de Proyecto de Plan, Memoria](https://www.aguasgrancanaria.com/pdfs/Inundaciones/01-ES120_PH_PPP-Memoria.pdf).
- [BOE-A-2020-1066](https://www.boe.es/buscar/act.php?id=BOE-A-2020-1066), art. 7
  (periodos horarios), consolidated text of 05-02-2025.
- EMALSA (31 May 2024), note on iAgua giving Las Palmas III at 3.76 kWh/m3:
  <https://www.iagua.es/noticias/emalsa/emalsa-decadas-progreso-desalacion-y-reutilizacion-palmas-gran-canaria>.
- MITECO (2023). Informe de seguimiento de Planes Hidrológicos y Recursos Hídricos,
  Apéndice 1.17, Demarcación Hidrográfica de Gran Canaria:
  <https://www.miteco.gob.es/content/dam/miteco/es/agua/temas/planificacion-hidrologica/17-GCA-2023.pdf>.
- Morales, A. (5 May 2025). [La seguridad hídrica de Gran Canaria](https://www.eldiario.es/canariasahora/opinion/seguridad-hidrica-gran-canaria_132_12270963.html).
  elDiario.es; and [Seguridad hídrica](https://antoniomoralesgc.com/seguridad-hidrica/)
  (11 April 2022).
- REData, Red Eléctrica: Canary emissions and generation by technology, geo 8742,
  2025 and 2026.
- Gobierno de Canarias (2025). [Anuario Energético de Canarias 2023](https://www.gobiernodecanarias.org/energia/descargas/SDE/Portal/Publicaciones/AnuarioEnergeticodeCanarias-2023.pdf).
- Gobierno de Canarias. Anuario Energético de Canarias 2024: Tabla 143 (wind capacity,
  PDF page 212) and Tabla 154 (PV capacity by connection type, PDF page 236), Gran
  Canaria at 31 December 2024; PDF retrieved 2026-12-15.

## Citation and licence

Cite with [CITATION.cff](CITATION.cff). Code under the [MIT licence](LICENSE).
