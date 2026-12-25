# Readings: what the numbers mean

The meaning, unit and direction of the ten datasets the tool uses most. M2 turns this page into
`config/readings.yaml`. **The owner checks it before M2 starts.**

Checked on 25 December 2026 against Elia's field descriptions and against the data itself. Where the
two do not settle a point, it is under "Decisions on the open points".

## Rules for all datasets

- Values in `ods` datasets come from Elia Open Data (CC BY 4.0). Times are stored in UTC and shown in
  Brussels time.
- A power value (MW) is the average over its period. Energy = MW × hours of the period, so a
  quarter-hour is MW × 0.25 = MWh.
- An empty value is **missing, not zero**. The answer says how many are missing.
- A value of a kind not listed here is not totalled or given a direction.

## The ten datasets

Link for each: `https://opendata.elia.be/explore/dataset/<id>/`

| # | Dataset and field | Meaning | Unit | Period | Direction or sign | Checked |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `ods026` `physicalflowatborder` | Physical flow on one border | MW | 15 min | **Positive = export from Belgium**, negative = import (Elia's words) | [ ] |
| 2 | `ods201` `generatedpower` | Generation in Belgium per fuel | MW | 15 min | Never negative | [ ] |
| 3 | `ods001` `totalload` | Total load on the Belgian grid, losses included | MW (**Elia writes `0`**) | 15 min | Consumption | [ ] |
| 4 | `ods134` `imbalanceprice` | Price for settling imbalances | EUR/MWh | 15 min | Can be negative | [ ] |
| 4 | `ods134` `systemimbalance` | Imbalance of the Belgian system | MW | 15 min | **Negative = shortage**, positive = surplus; −25 to +25 MW counts as balanced | [ ] |
| 5 | `ods202` | Outage messages of power plants over 100 MW | MW | From start to end | `technicalpmax` minus `availablepowerduringoutage` = lost capacity | [ ] |
| 6 | `ods203` | Outage messages of the 380/220 kV grid | none | From start to end | Future dates are indicative (Elia's words) | [ ] |
| 7 | `ods031` `measured` | Wind generation, measured and scaled up | MW | 15 min | Small negative values occur (lowest −85) | [ ] |
| 8 | `ods032` `measured` until 25 Oct 2026, `ods209` `measured_upscaled` after | Solar generation, measured and scaled up | MW (`ods209` field has no unit; Elia's description says MW) | 15 min | Never negative | [ ] |
| 9 | `ods074` `congbearea_redispatchingandcountertrading` | Net cost of solving congestion in the Belgian area | EUR | 1 month | Positive = cost, negative = income | [ ] |
| 10 | `ods192` `production` and `consumption` | CO2 per kWh produced in Belgium, and per kWh used | g CO2eq/kWh | 1 hour | | [ ] |

### How to add them up

| Dataset | Rule |
| --- | --- |
| `ods026` | Five borders: France, Germany, Luxembourg, Netherlands, UnitedKingdom (Nemo Link). Their sum is the net flow. Import and export are totalled separately |
| `ods201` | Split by `fueltypeentsoe` (12 fuels). Do not use `fueltypepublication` as well. Imports are not included |
| `ods031` | Add all parts (offshore and onshore, region, grid connection). There is no total row |
| `ods032` | Use `region = Belgium` only. All rows together count the same energy three times |
| `ods209` | Use `region = Belgium` and `gridconnectiontype = Total` only |
| `ods134` | Average, minimum and maximum. Prices are never added up |
| `ods192` | Average. About 1,900 of 19,500 hours since October 2024 are missing |
| `ods074` | Add whole months only |

### Which messages count

| Dataset | Rule |
| --- | --- |
| `ods202` | Per `mrid` take the highest `version`, then keep the rows with `outagestatus = Active`. One version can hold both `Active` and `Dismissed` rows. One message has many rows, one per step of available power |
| `ods203`, rows with an `id` (from 2025) | Per `id` take the highest `version`. Count it only if its status is `Active` |
| `ods203`, rows without an `id` (most older rows) | No identifier and no version. Count rows with the same asset, start and end once. See decision 3 |

### Quality marks

`ods134` has `qualitystatus`: `Validated`, `NotValidated` or `DataIssue`. All are used, and the answer
says how many were not validated and how many have a data issue. Elia validates a month after the 15th
of the next month.

## Decisions on the open points

The owner accepted all six proposals on 25 December 2026.

| # | What the data showed | Rule | Owner |
| --- | --- | --- | --- |
| 1 | `ods026`: 12 quarter-hours above 6,000 MW on the French border, up to 13,146 MW (5 March 2021). This looks too high to be real. I found no quality mark for it | Use the values, and warn when one border is above 6,000 MW | Accepted |
| 2 | `ods201`: `Hydro Pumped Storage` is empty for about 6 of 10 quarter-hours and `Wind Offshore` for about 1 of 10. An empty value may mean "not running", but Elia does not say so | Treat as missing and say so. Never read it as zero | Accepted |
| 3 | `ods203` without `id`: an `Active` and a `Cancelled` row for the same outage cannot be linked for certain | Drop an outage if a `Cancelled` row has the same asset, start and end, and say that older data is less certain | Accepted |
| 4 | `ods202`: 291 rows have more available power than the unit's maximum | Count the lost capacity as 0 there, and say how many rows | Accepted |
| 5 | `ods074` has two totals, "BE area" (actions activated in the Belgian area) and "BE system" (actions for the Belgian system). Since 2019 they differ: 16.0 and 15.4 million EUR | Use "BE area" and name it in the answer | Accepted |
| 6 | `ods134` `systemimbalance`: the field description gives no sign. Elia's [imbalance price page](https://www.elia.be/en/electricity-market-and-system/imbalance-price-explanation-methodology) does: when it is positive, Elia activates downward reserves. The data agrees: below −500 MW the price averaged 497 EUR/MWh, above 500 MW it averaged −395. The page also says the price formula will change | Negative = shortage | Accepted |

## Not in the ten

M2 also needs these; they are simple.

| Series | Meaning | Unit | Period |
| --- | --- | --- | --- |
| `ods009` `nettransfercapacity` | Day-ahead forecast of the capacity to and from the United Kingdom only; `direction` is `Export` or `Import` | MW | 1 hour |
| `core:day_ahead_price` | Day-ahead price in Belgium (ENTSO-E, needs a token) | EUR/MWh | As published |
| `core:load_actual` | Actual total load (ENTSO-E, needs a token) | MW | As published |

`ods160` (flows) and `ods162` (imbalance prices) hold today and yesterday. They follow the rules of
`ods026` and `ods134`. `ods047`, the price archive before 22 May 2024, has other fields and gets its own
reading if it is needed.
