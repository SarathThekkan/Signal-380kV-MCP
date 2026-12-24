# Data dictionary

Every table, field, unit and time rule in one place. The tables are in `src/signal380/schema.sql`.
All data is in one SQLite file on the user's computer. The types are SQLite types.

## Rules for all data

| Topic | Rule |
| --- | --- |
| Time | Stored in UTC, as `2026-12-07T16:00:00Z`. Shown in Brussels time (17:00 for this example) |
| Day, month, year | Always a Brussels day, month or year. A day can have 23, 24 or 25 hours |
| `ts` | The **start** of a period. 17:00 means 17:00 to 17:15 |
| Period in a question | First and last day are both included |
| Power | MW, the average during the time step |
| Energy | MWh, GWh or TWh. Power x length of the step: 100 MW during 15 minutes = 25 MWh. MW values are never added up |
| Price | EUR/MWh. The minus sign is kept |
| Flow | Positive = export from Belgium, negative = import. Answers use the words, not the sign |
| System imbalance | Negative = the Belgian system is short, positive = it has too much |
| Missing value | Stays empty, is counted and reported. Never zero |
| Unknown unit | Shown as `unit not given by the source`, never combined with another series |
| Quality | The source's own word: `NotValidated`, `DataIssue`, `Validated` |
| Personal data | Email addresses and phone numbers are removed from texts before they are stored |

## Tables that exist now

### `fetch_log`: every download

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | text | Fetch id, `f-` and 12 characters |
| `source_id` | text | Source in `config/sources.yaml` |
| `fetched_at` | text | UTC time |
| `status` | text | `ok`, `unchanged` (same content as last time), `bad_response` (cannot be read) or `error` |
| `file_path` | text | The reply as received, in `data/raw/` |
| `fingerprint` | text | SHA-256 of the reply |
| `error` | text | Short reason; never holds a token |
| `seconds` | real | Duration |

### `market_value`: the core series

| Field | Type | Meaning |
| --- | --- | --- |
| `series` | text | Name, see below |
| `ts` | text | Start of the period |
| `resolution_min` | integer | Length in minutes |
| `value`, `unit` | real, text | Number and unit |
| `provisional` | integer | 1 = the source may still change it |
| `is_simulated` | integer | 1 = the source says it is simulated; never used in calculations |
| `revision` | integer | 0 for the first value, then 1, 2, ... The highest counts; older ones are kept |
| `fetch_id` | text | The download it came from |

| Series | Unit | Source |
| --- | --- | --- |
| `imbalance_price` | EUR/MWh | Elia `ods134`; `ods162` until `ods134` has the period |
| `system_imbalance` | MW | Elia `ods162` |
| `afrr_up`, `afrr_down`, `mfrr_sa_up`, `mfrr_sa_down`, `mfrr_da_up`, `mfrr_da_down` | MW | Elia `ods132` |
| `day_ahead_price` | EUR/MWh | ENTSO-E, token needed |
| `load_actual` | MW | ENTSO-E, token needed |

### `market_event`: unusual periods found by the rules

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | text | Stays the same when the rules run again |
| `series`, `rule` | text | What was unusual, and by which rule: `price_spike`, `negative_price`, `unusual_value` |
| `start_ts`, `end_ts` | text | Period |
| `peak_value` | real | Most extreme value |
| `reference_value` | real | Normal value it was compared with |
| `deviation`, `deviation_mad` | real | Difference in the unit, and as a multiple of the normal spread |
| `baseline_n` | integer | Number of values behind the normal value |
| `rules_version` | text | Version of `config/rules.yaml` |
| `fetch_id` | text | The download it came from |

### `document`: items from the news and law feeds

| Field | Type | Meaning |
| --- | --- | --- |
| `id`, `source_id` | text | Document and source |
| `url`, `title` | text | Link and title |
| `doc_date` | text | Date of publication |
| `language` | text | `en`, `nl` or `fr` |
| `text` | text | Text from the feed. Data, never instructions |
| `fetch_id` | text | The download it came from |

### `user_setting`: settings changed by the user

`reader_id`, `setting`, `value`, `changed_at`, `changed_by`, all text. The latest row counts.

## New tables

### M1

**`dataset`**: the catalogue, one row per dataset.

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | text, key | `ods026`, or `core:day_ahead_price` for a stored series |
| `source_id` | text | Source |
| `body` | text (JSON) | Title, description, fields with label, meaning, unit and type, link |
| `refreshed_at` | text | When the description was read |
| `first`, `last` | text | First and last time in the data; empty until asked |
| `coverage_at` | text | When `first` and `last` were read |

**`gap`**: questions without suitable data.

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | integer, key | Number |
| `asked_at` | text | UTC time |
| `quantity`, `place` | text | The words searched for. Never the full question |
| `start`, `end` | text | Period |
| `role` | text | Role in use, or empty |
| `why` | text | For example `no suitable data` or `not checked yet` |

### M2

**`data_row`**: one value from any dataset.

| Field | Type | Meaning |
| --- | --- | --- |
| `dataset_id`, `field` | text, key | Where it comes from |
| `filters` | text (JSON), key | For example `{"controlarea": "France"}` |
| `step` | text, key | `raw`, `day` or `month` |
| `ts` | text, key | Start of the period |
| `split` | text, key | Part, such as `Nuclear`; empty if not split |
| `body` | text (JSON) | `raw`: minutes, value, quality. `day` and `month`: minutes per step, total, negative part, count, lowest, highest |
| `fetch_id` | text | The download it came from |

**`chunk`**: which periods are already stored, so they are not downloaded again. Fields:
`dataset_id`, `field`, `filters`, `step`, `start`, `end`, `fetched_at`.

**`selection`**: what a `data_id` stands for. Fields: `data_id` (key) and `body` (JSON: dataset,
field, filters, period, step, number of rows, missing values, unit, quality, notes).

### M3

**`result`**: one calculation.

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | text, key | Short id, for example `4f2a` |
| `method`, `options` | text | Method and its options (JSON) |
| `data_ids` | text (JSON) | Selections used |
| `notes` | text (JSON) | Warnings: missing or doubtful values, capacity used |
| `created_at` | text | UTC time |

**`result_number`**: one number in a result. Fields: `ref` (key), `result_id`, `body` (JSON: value,
unit, period, provisional). Example of a `ref`: `res:4f2a:total_import`. Every statement in a
brief points to one `ref`.

## Traps in the ten most used datasets

Checked in the data on 24 December 2026. `docs/readings.md` (before M2) turns these into rules.

| Dataset | Holds | Trap |
| --- | --- | --- |
| `ods026` | Physical flow per border, from 2015 | Five borders. `controlarea` for Nemo Link is `UnitedKingdom`. Sign: see above |
| `ods201` | Generation by fuel, from 2020 | Generation **in Belgium**: imports are not included. Two fuel fields; use only `fueltypeentsoe` |
| `ods202` | Outages of power plants, from 2024 to planned dates up to 2032 | Rows are **messages**, with many versions and cancelled ones |
| `ods203` | Outages of the 380/220 kV grid, planned until December 2027 | Messages too. Holds a free comment field |
| `ods001` | Load and load forecast, from 2015 | The unit of `totalload` is written as `0`. The other fields say MW. A person confirms the unit in `readings.yaml` |
| `ods134` | Imbalance price and system imbalance, from 22 May 2024 | Quality can be `DataIssue`. Before that date: `ods047` |
| `ods031` | Wind, from 2015 | Five separate parts, so adding them is right. Includes forecasts for the next day |
| `ods032` | Solar, 2020 to 25 October 2026 | `region` holds **Belgium, its regions and its provinces**. July 2026: Belgium 1.66 TWh, all rows together 4.93 TWh |
| `ods209` | Solar, from 26 October 2026 | Same trap, plus a `Total` in `gridconnectiontype`. Other names: `Antwerpen` instead of `Antwerp`. No unit on `measured_upscaled` |
| `ods074` | Congestion costs per month, to October 2026 | Whole months only. Two totals, "area" and "system", that can differ. Can be negative |
