# MCP engine (M1 to M4) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A local MCP server that finds, fetches and analyses public Elia data, answers "what if" questions, and returns checked briefs and reports inside Claude Desktop.

**Architecture:** One stdio server (`mcp_server.py`) registers small tool modules. The tools call plain Python modules (catalogue, dataset, methods, scenarios, brief) that work on the existing SQLite store. Calculation functions are pure and never touch the network; only `catalogue.py` and `dataset.py` fetch, always through `sources.fetch`.

**Tech Stack:** Python 3.11+, SQLite, pydantic, PyYAML, httpx (existing), vl-convert (existing), `mcp` 2.4.1 (new).

**Spec:** `docs/design.md`

**Scope:** This is the first of four plans. It ends at the "Stop and review" row of the spec. Later plans: M5 to M8 (gas price, regulation, roles, acceptance), M9 to M11 (app, packages, Android), M12 to M14 (documentation, release, video, post). They are written after the review, because the review may change them.

## Global Constraints

- The rules in `CLAUDE.md` apply to every task: tests first, mypy strict, ruff clean, complexity 10 or less, all HTTP through `sources.fetch`, all SQL parameterised, no internet in tests except those marked `live`.
- `python check.py` is green before every commit. Commit messages start with the task id (`M1:`). Push only after a milestone (M1, M2, M3 with M3b, M4), when the owner says yes.
- The repository is public: no private data, no email address, nothing from `private/`. Add files by name, never `git add -A`.
- Times are stored in UTC. Days, months and years are Europe/Brussels days, months and years.
- Limits: three years and 200,000 rows per `get_data` call, 20 downloads in 10 minutes, preview of at most 20 rows, `find_data` returns at most five datasets.
- No tool takes a web address or a file path.
- Text from sources is returned only in fields named `source_text` or in catalogue descriptions, never mixed with instructions.
- Exact texts: `no suitable data`; `not checked yet`; `unit not given by the source`; `This needs the free ENTSO-E token. You can add it in Settings.`; `This does not show a cause.`
- The server writes nothing to stdout; logging goes to stderr.
- Look up `mcp` calls with Context7 (`/modelcontextprotocol/python-sdk`, version 2.4.1) before writing them.

## Review Focus

1. **Summer and winter time:** a day of 23 or 25 hours, and the repeated hour in October. Totals must use the real number of hours. Pinned in Task 9.
2. **Missing values in a period:** a gap must not count as zero, and the answer must say how many values are missing. Pinned in Task 9.
3. **A period that ends in the future or today:** results must state the last value actually present. Pinned in Task 6.
4. **The source is offline or returns an error page:** stored data is still used and labelled with its fetch time; without stored data the tool gives a plain error. Pinned in Task 6.
5. **A place or name the data does not have**, such as "Spain": the answer is `no suitable data` with the known places, never an empty total of 0. Pinned in Task 8.

## File Structure

| File | Responsibility |
| --- | --- |
| `src/signal380/sources.py` (modify) | Checked sub-paths, per-source size and time limits, `is_set_up` |
| `src/signal380/schema.sql` (modify) | New tables |
| `src/signal380/catalogue.py` | Dataset descriptions: refresh, load, find |
| `src/signal380/readings.py` | Loads and validates `terms.yaml`, `readings.yaml`, `outlooks.yaml` |
| `src/signal380/dataset.py` | `get_data`: download, store, select |
| `src/signal380/query.py` | One request to an Elia dataset |
| `src/signal380/shape.py` | Rows per day or month, gaps, notes |
| `src/signal380/messages.py` | Latest active version of outage messages, joined outages |
| `src/signal380/methods.py` | Pure calculations |
| `src/signal380/compare.py` | Comparing periods, events and series |
| `src/signal380/influence.py` | The three checks of an influence question |
| `src/signal380/analysis.py` | Loads selections, runs a method, stores results with refs |
| `src/signal380/scenarios.py` | "What if" calculations |
| `src/signal380/plots.py` | Chart specifications from stored results |
| `src/signal380/brief.py` | Checks statements, builds briefs |
| `src/signal380/report.py` | The report as one HTML file |
| `src/signal380/mcp_server.py` | Creates the server, runs it |
| `src/signal380/mcp_data.py`, `mcp_briefing.py` | Thin tool wrappers |
| `config/terms.yaml`, `readings.yaml`, `outlooks.yaml`, `datasets.yaml`, `searches.yaml` | Hand-kept knowledge and the search test |
| `tests/record_fixtures.py` | Run by hand: saves real replies to `tests/fixtures/mcp/*.json.gz` |

---

## M1 Catalogue

### Task 1: Project setup and safe sub-paths

**Files:**
- Modify: `pyproject.toml`, `src/signal380/sources.py`, `config/sources.yaml`
- Test: `tests/test_fetch.py`, `tests/test_sources.py`

**Interfaces:**
- Produces: `fetch(source_id, params=None, *, path="", ...) -> Raw`; `is_set_up(source: Source) -> bool`; new `Source` fields `paths: str | None = None`, `timeout_s: float = TIMEOUT_S`, `max_bytes: int = MAX_BYTES`.

- [ ] **Step 0: Replace the two ENTSO-E replies** in `tests/fixtures/entsoe/` by made-up samples with the same structure, and change the two expected values in `tests/test_entsoe.py`. The recorded ones may not be published. They are also in the local history, so a new history starts here, before anything is pushed.
- [ ] **Step 1: Prepare.** Add `"mcp==2.4.1"` to the dependencies in `pyproject.toml`. With the owner's yes, create a virtual environment and run `python -m pip install -e ".[dev]"` in it. Expected: `python -c "import mcp, signal380"` prints nothing.
- [ ] **Step 2: Write the failing tests** (reuse the mock transport already in `test_fetch.py`):

```python
def test_path_is_added_to_the_base_url():      # request goes to .../catalog/datasets/ods026/exports/json
def test_path_outside_the_pattern_is_refused():
    for bad in ("../secret", "ods026/exports/csv", "ods026/exports/json?x=1", "http://evil.test"):
        with pytest.raises(SourceError, match="path not allowed"): ...
def test_path_on_a_source_without_paths_is_refused():
def test_is_set_up_is_false_without_the_key(monkeypatch):   # and true for a source with auth_env null
def test_source_limits_override_the_defaults():             # max_bytes from the register is used
```

- [ ] **Step 3: Run** `python -m pytest tests/test_fetch.py tests/test_sources.py`. Expected: the new tests fail.
- [ ] **Step 4: Implement.** `path` is allowed only if `re.fullmatch(source.paths, path)`. The host check runs on the full address. An argument `max_bytes` given by a caller still wins. Register row:

```yaml
  - id: elia_od_catalogue
    name: Elia Open Data, catalogue and all datasets
    kind: market
    format: json
    base_url: https://opendata.elia.be/api/explore/v2.1/catalog/datasets
    paths: "[a-z0-9_-]+(/exports/json|/records)?"
    allowed_hosts: [opendata.elia.be]
    refresh_min: 1440
    timeout_s: 60
    max_bytes: 62914560
    auth_env: null
    terms_status: checked
    terms_note: CC BY 4.0, read on 24 December 2026. Documented API only.
```

- [ ] **Step 5: Run** `python check.py`. Expected: all `ok`.
- [ ] **Step 6: Commit** the named files: `M1: checked dataset paths; mcp 2.4.1 for the tool server`.

### Task 2: The catalogue

**Files:**
- Create: `src/signal380/catalogue.py`, `config/datasets.yaml`, `tests/record_fixtures.py`, `tests/test_catalogue.py`
- Modify: `src/signal380/schema.sql`

**Interfaces:**
- Consumes: `fetch(..., path=...)`.
- Produces:

```python
class Field(BaseModel): name: str; label: str; meaning: str; unit: str | None; type: str
class Dataset(BaseModel):
    id: str; source_id: str; title: str; description: str; fields: list[Field]
    time_field: str | None; first: str | None; last: str | None; url: str
def refresh(conn, fetch=sources.fetch, raw_dir=sources.RAW_DIR) -> int      # datasets stored
def load(conn, dataset_id: str) -> Dataset | None
def coverage(conn, dataset_id, fetch=..., raw_dir=...) -> tuple[str | None, str | None]
```

Table: `dataset(id PRIMARY KEY, source_id, body, refreshed_at, first, last, coverage_at)`; `body` is the JSON of `Dataset`.

- [ ] **Step 0: Add one test marked `live`** (`tests/test_live_elia.py`): the catalogue still has the fields the code reads.
- [ ] **Step 1: Record** the two catalogue pages (`limit=100`, `offset=0` and `100`) with `python tests/record_fixtures.py catalogue`. The script uses `sources.fetch` and writes gzip files.
- [ ] **Step 2: Write the failing tests:**

```python
def test_refresh_stores_every_dataset(conn):     assert refresh(conn, fetch=recorded) == 110
def test_fields_carry_unit_and_meaning(conn):    # ods026.physicalflowatborder has unit "MW"
def test_time_field_is_the_first_date_field(conn):  # ods026 "datetime", ods202 "startdatetime"
def test_html_is_removed_from_descriptions(conn):   # "&gt;" becomes ">", no tags
def test_failed_refresh_keeps_the_old_catalogue(conn):
def test_coverage_is_asked_once_a_day(conn):     # second call within 24 h makes no request
```

- [ ] **Step 3: Run** `python -m pytest tests/test_catalogue.py`. Expected: import error.
- [ ] **Step 4: Implement.** Coverage uses `/records` with `select=min(<time_field>) as first,max(<time_field>) as last`, `limit=1`. It is asked only for candidates in `find`, not for all 110. `config/datasets.yaml` adds entries for the stored ENTSO-E series: ids `core:day_ahead_price` and `core:load_actual`, with their `source_id`. `refresh` loads both.
- [ ] **Step 5: Run** the tests, then `python check.py`. Expected: green.
- [ ] **Step 6: Commit:** `M1: catalogue of all Elia datasets`.

### Task 3: Terms and search

**Files:**
- Create: `src/signal380/readings.py`, `config/terms.yaml`, `config/searches.yaml`, `tests/test_search.py`
- Modify: `src/signal380/catalogue.py`, `src/signal380/schema.sql`

**Interfaces:**
- Produces:

```python
class Term(BaseModel): words: list[str]; means: str; dataset: str | None = None; field: str | None = None
class Place(BaseModel): words: list[str]; field_values: dict[str, str]; capacity_mw: float | None = None; source_url: str | None = None
class Terms(BaseModel): terms: list[Term]; places: list[Place]
def load_terms(path=...) -> Terms                       # readings.py
class Hit(BaseModel): dataset_id: str; title: str; why: str; first: str | None; last: str | None; url: str
class Miss(BaseModel): dataset_id: str; title: str; why: str
class Found(BaseModel): hits: list[Hit]; near_misses: list[Miss]; message: str = ""
def find(conn, quantity: str, place: str | None, start: date, end: date, today: date) -> Found   # catalogue.py
```

Table: `gap(id INTEGER PRIMARY KEY, asked_at, quantity, place, start, end, role, why)`.

- [ ] **Step 1: Write `config/terms.yaml`** in EN, NL, FR and DE. It must hold at least: electricity import, export, physical flow, energy exchange (all `ods026`); energy mix, generation by fuel (`ods201`); outage, maintenance, unavailability (`ods202`); grid outage (`ods203`); load, consumption (`ods001`); imbalance price, system imbalance (`ods134`); day-ahead price, wholesale price (`core:day_ahead_price`); wind (`ods031`); solar, photovoltaic (two rows: `ods032` until 25 October 2026, `ods209` after it; the period decides). Places: France, Netherlands, Germany, Luxembourg, United Kingdom with their `controlarea` value; Nemo Link = `UnitedKingdom`, `capacity_mw: 1000`, with a source address checked by the owner.
- [ ] **Step 2: Write `config/searches.yaml`:** the 30 rows of `docs/test-plan.md` as `{quantity, place, start, end, expect}`, 10 per language EN, NL, FR. Five have `expect: null`: gas price, carbon price, hydrogen price, retail tariff, electricity price in Spain.
- [ ] **Step 3: Write the failing tests:**

```python
def test_at_least_27_of_30_searches_are_right(conn):  # prints the misses
def test_all_five_gaps_are_reported(conn):            # hits == [] and message == "no suitable data"
def test_an_ended_archive_is_a_near_miss(conn):       # why contains "ends on 21 May 2024"
def test_plans_in_the_future_are_found(conn):         # outages of power plants, 2027 -> ods202
def test_live_dataset_before_archive(conn):           # "imbalance price" December 2026 -> ods134 first
def test_gap_row_holds_no_full_question(conn):        # only the six columns of the table
def test_a_source_that_is_not_set_up_is_named(conn):  # day-ahead without key: the exact token text
```

- [ ] **Step 4: Run** `python -m pytest tests/test_search.py`. Expected: fail.
- [ ] **Step 5: Implement `find`.** Order: (1) an exact term with a `dataset` wins; (2) otherwise every word of the quantity, after simple plural removal, is in the title or in one field's name or label; (3) coverage must include the period, where an end in the future is cut to today, except for datasets that hold plans, such as `ods202` and `ods203`; (4) terms checked. Data that stops at most two days before the end of the period still fits, with the last date in `why`. At most five hits.
- [ ] **Step 6: Run** the tests. If fewer than 27 are right, improve `terms.yaml`, not the expected answers.
- [ ] **Step 7: Commit:** `M1: search with energy terms, gaps reported and logged`.

### Task 4: The server, connected to Claude Desktop

**Files:**
- Create: `src/signal380/mcp_server.py`, `src/signal380/mcp_data.py`, `tests/test_mcp.py`
- Modify: `src/signal380/cli.py`

**Interfaces:**
- Produces: `create_server(db_file: Path) -> MCPServer`; command `python -m signal380 mcp`; `mcp_data.register(server, db_file) -> None`.

- [ ] **Step 1: Write the failing tests** with the library's in-memory `Client`:

```python
async def test_find_data_returns_structured_hits():   # structured_content["hits"][0]["dataset_id"] == "ods026"
async def test_bad_period_is_a_tool_error():          # end before start: is_error, text names both dates
async def test_descriptions_state_when_to_use_the_tool():  # every tool has a description over 80 characters
def test_nothing_is_printed_to_stdout(capsys):
```

- [ ] **Step 2: Run** `python -m pytest tests/test_mcp.py`. Expected: import error.
- [ ] **Step 3: Implement.** Each call opens its own database connection and closes it, because tools may run in different threads. `ValueError` and `SourceError` become tool errors with a plain text. The server's `instructions` begin, within 512 characters: "Use find_data before get_data. Use only numbers returned by these tools. When a tool says 'no suitable data', tell the reader; do not substitute other data. Finish with make_brief."
- [ ] **Step 4: Run** the tests and `python check.py`. Expected: green.
- [ ] **Step 5: Connect.** Show the owner the exact entry for Claude Desktop's settings file; the owner adds it and restarts Claude Desktop. Ask: "Which data is there on electricity import from France in 2026?" Expected: Claude calls `find_data` and names `ods026`.
- [ ] **Step 6: Commit:** `M1: MCP server with find_data`.

---

## M2 Data

### Task 5: Readings

**Files:**
- Create: `config/readings.yaml`, `tests/test_readings.py`
- Modify: `src/signal380/readings.py`

**Interfaces:**
- Produces:

```python
Kind = Literal["power", "energy", "price", "capacity", "count", "share", "messages"]
class Reading(BaseModel):
    dataset: str; field: str | None; kind: Kind; split_by: str | None = None
    unit: str | None = None            # only where the source gives none or a wrong one
    whole: dict[str, str] = {}         # rows that hold the total; the others are parts of it
    positive_means: Literal["export", "import"] | None = None
    message_id: str | None = None; version: str | None = None; status: dict[str, str] | None = None
    quality_field: str | None = None; source_url: str; checked_on: date
def load_readings(path=...) -> dict[tuple[str, str | None], Reading]
```

- [ ] **Step 1: Write the failing tests:** a duplicate dataset and field is refused; `kind: messages` without `message_id`, `version` and `status` is refused; `kind: power` is refused unless the catalogue unit or `unit` is MW; without a filter only the rows in `whole` are used (solar July 2026 is 1.66 TWh, not 4.93); every dataset named exists in the recorded catalogue.
- [ ] **Step 2: Run**, expect failures. **Step 3: Implement.**
- [ ] **Step 4: Write the rows** for `ods026`, `ods201` (`split_by: fueltypeentsoe`), `ods202`, `ods001`, `ods134` (two fields), `ods031`, `ods032` and `ods209` (`whole`: region Belgium, and for `ods209` also connection type Total), `ods009`, `core:day_ahead_price`, `core:load_actual`. The owner checks each against the dataset's own description and sets `checked_on`.
- [ ] **Step 5: Run** `python check.py` and **commit:** `M2: checked meaning, unit and direction per dataset`.

### Task 6: Download, store, select

**Files:**
- Create: `src/signal380/dataset.py`, `tests/test_dataset.py`
- Modify: `src/signal380/schema.sql`, `tests/record_fixtures.py`

**Interfaces:**
- Produces:

```python
Step = Literal["raw", "day", "month"]
class Selection(BaseModel):
    data_id: str; dataset_id: str; field: str; filters: dict[str, str]; start: str; end: str
    step: Step; rows: int; missing: int; last_value_at: str | None; unit: str | None
    fetched_at: str; quality: dict[str, int]; notes: list[str]; preview: list[dict[str, Any]]
def get_data(conn, dataset_id, field, filters, start: date, end: date, step: Step = "raw",
             fetch=sources.fetch, raw_dir=sources.RAW_DIR, now: datetime | None = None) -> Selection
def rows(conn, data_id: str) -> list[dict[str, Any]]
```

`start` and `end` are Brussels days, both included. A row has `ts, minutes, split, value, quality` (`raw`) or `bucket, minutes, split, total, negative, count, low, high` (`day`, `month`).

Tables: `data_row(dataset_id, field, filters, step, ts, split, body, fetch_id, PRIMARY KEY(dataset_id, field, filters, step, ts, split))`; `chunk(dataset_id, field, filters, step, start, end, fetched_at)`; `selection(data_id PRIMARY KEY, body)`.

- [ ] **Step 1: Record** fixtures: `ods026` raw for France and UnitedKingdom, 1 January to 23 December of 2025 and 2026; `ods201` by month for the same periods; `ods026` by month for all borders; `ods134` raw for 1 to 23 December 2026 and its monthly maximum since May 2024.
- [ ] **Step 2: Write the failing tests:**

```python
def test_a_year_of_quarter_hours_is_one_selection(conn):   # rows == 34272, missing == 0
def test_monthly_energy_mix_is_small(conn):                 # ods201, step "month": rows == 144
def test_stored_period_makes_no_request(conn):
def test_recent_chunk_is_fetched_again_after_an_hour(conn): # an old closed year is not
def test_limits(conn):          # over 3 years, over 200,000 rows: the message suggests step "day" or "month"
def test_21st_download_in_ten_minutes_is_refused(conn):
def test_unknown_field_or_filter_is_refused(conn):          # before any request
def test_filter_value_is_escaped(conn):                     # "O'Brien" cannot close the string
def test_future_end_reports_the_last_value(conn):           # last_value_at is the last real row, note says so
def test_offline_uses_stored_rows_with_a_note(conn):        # note holds the fetch time; no rows: SourceError
def test_core_series_come_from_market_value(conn):          # same row shape
```

- [ ] **Step 3: Run**, expect failures.
- [ ] **Step 4: Implement.** Requests go one after another, never at the same time (the source becomes slow). One request per calendar year to `/exports/json` with `limit=-1`. For `day` and `month` the source calculates: `select=sum(f) as total,count(f) as count,min(f) as low,max(f) as high`, `group_by=<split>,resolutioncode,date_format(datetime,'yyyy-MM') as bucket`, `timezone=Europe/Brussels`. A second request with `and f<0` gives `negative`; it is made only when the reading has `positive_means`. Store with one `executemany` upsert per chunk. A chunk is fresh if its end is more than 45 days before the fetch, or if it was fetched less than 60 minutes ago.
- [ ] **Step 5: Run** the tests and `python check.py`. Expected: green, and the test file finishes in under 20 seconds.
- [ ] **Step 6: Commit:** `M2: download and store any Elia dataset, raw or as totals`.

### Task 7: Outage messages

**Files:**
- Create: `src/signal380/messages.py`, `tests/test_messages.py`

**Interfaces:**
- Produces:

```python
class Outage(BaseModel):
    unit: str; start: str; end: str; capacity_mw: float; available_mw: float
    planned: bool; reason: str; message_ids: list[str]; updated: str
def current(rows: list[dict[str, Any]], reading: Reading) -> list[dict[str, Any]]
def outages(rows: list[dict[str, Any]], reading: Reading) -> list[Outage]
def lost_mwh(outage: Outage, start: datetime, end: datetime) -> float
```

- [ ] **Step 1: Record** `ods202` for units like DOEL and TIHANGE: overlapping 2026, and overlapping 2027.
- [ ] **Step 2: Write the failing tests:**

```python
def test_1457_rows_are_21_messages():                # distinct message ids
def test_a_message_cancelled_later_is_gone():        # latest version Dismissed; an older Active one does not count
def test_ramp_rows_do_not_become_separate_outages(): # 101 rows of one message: one outage
def test_doel_4_was_out_twice_in_2026():             # 1 April to 20 October, and 24 to 31 October
def test_planned_2027():  # DOEL 4 2027-04-01 to 2027-10-31, TIHANGE 3 2027-04-03 to 2027-11-01, Brussels dates
def test_closed_unit_is_kept_apart():                # DOEL 2 ends in 2100: reason holds the closing text
```

- [ ] **Step 3: Run**, expect failures.
- [ ] **Step 4: Implement.** A full outage is a period with `available_mw` 0. Periods of the same unit that touch or overlap are joined. Rows with reduced power are ramps: they extend no outage and are counted in `lost_mwh` only through their own time.
- [ ] **Step 5: Run**, then **commit:** `M2: outages from the latest active message only`.

### Task 8: `get_data` as a tool, missing token, foreign plants

**Files:**
- Modify: `src/signal380/mcp_data.py`, `src/signal380/dataset.py`, `config/sources.yaml`
- Test: `tests/test_mcp.py`, `tests/test_live_entsoe.py` (marked `live`)

**Interfaces:**
- Produces: tool `get_data(dataset, field, start, end, place=None, split_values=None, step="raw") -> Selection`.

- [ ] **Step 1: Write the failing tests:**

```python
async def test_place_becomes_a_filter():          # "Nemo Link" -> controlarea UnitedKingdom
async def test_unknown_place_lists_known_ones():  # "Spain": "no suitable data" and the five borders
async def test_preview_is_at_most_20_rows():
async def test_missing_token_gives_the_exact_text():   # for core:day_ahead_price; not logged as a failed fetch
async def test_a_field_without_unit_says_so():         # "unit not given by the source"
```

- [ ] **Step 2: Run**, expect failures. **Step 3: Implement**, run, expect green.
- [ ] **Step 4: Check ENTSO-E outages by hand** (the owner's token is in `.env`; never print it): one `live` test asks for unavailability of production units in France for 16 to 19 December 2026 and looks for Chooz 2. If it works, add the source, a parser and a made-up sample with their own tests (ENTSO-E replies may not be published, see `docs/sources.md`). If not, write the result in section 7 of the design and go on; the reader then gives the dates.
- [ ] **Step 5: Measure** in Claude Desktop how long a tool may run: ask for one full year with an empty database. If Claude stops waiting, `get_data` returns `{"status": "still loading"}` after 50 seconds and continues in the background; add a test for that path.
- [ ] **Step 6: Commit:** `M2: get_data tool, clear message without the ENTSO-E token`.

---

## M3 Analysis

### Task 9: Energy, direction and stored results

**Files:**
- Create: `src/signal380/methods.py`, `src/signal380/analysis.py`, `tests/test_methods.py`, `tests/test_analysis.py`
- Modify: `src/signal380/schema.sql`

**Interfaces:**
- Produces:

```python
class Number(BaseModel):
    key: str; label: str; value: float; unit: str; start: str; end: str
    missing: int = 0; doubtful: int = 0
class Outcome(BaseModel): numbers: list[Number]; notes: list[str] = []
class Series(BaseModel): name: str; unit: str | None; reading: Reading | None; step: Step; rows: list[dict[str, Any]]
def summary(s: Series, per: Literal["all", "hour", "day", "week", "month"] = "all") -> Outcome
def total(s: Series) -> Outcome          # power: keys "import", "export", "net" or "energy", in GWh or TWh
# analysis.py
class Result(BaseModel): result_id: str; method: str; numbers: list[StoredNumber]; notes: list[str]
class StoredNumber(Number): ref: str     # "res:<result_id>:<key>"
def analyse(conn, method: str, data_ids: list[str], options: dict[str, Any]) -> Result
def number(conn, ref: str) -> StoredNumber | None
```

Tables: `result(id PRIMARY KEY, method, options, data_ids, notes, created_at)`; `result_number(ref PRIMARY KEY, result_id, body)`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_france_2026_total():
    # import 14.64 TWh, export 1.19 TWh, net import 13.46 TWh (abs=0.01), from raw rows and from month rows
def test_adding_power_values_is_refused():       # summary of a power series has no key "total"
def test_total_without_a_reading_is_refused():   # message "not checked yet"
def test_day_of_23_and_25_hours():               # constant 100 MW: 2,300 and 2,500 MWh; the repeated hour counts twice
def test_a_gap_is_not_zero():                    # 95 of 96 values: average over 95, missing == 1
def test_doubtful_values_are_counted():          # DataIssue -> doubtful == 1
def test_ref_points_to_one_number(conn):         # number(conn, ref).value == the value returned
def test_spike_7_december(conn):                 # highest 14,400 EUR/MWh at 17:00 Brussels, doubtful == 1
```

- [ ] **Step 2: Run**, expect failures.
- [ ] **Step 3: Implement.** Energy = value x minutes / 60. For `day` and `month` rows: energy = `total` x minutes / 60. Below 1,000 GWh the unit is GWh, otherwise TWh. `net` has the words "to Belgium" or "from Belgium" in its label. The result id is the first 8 characters of a SHA-256 over method, options, data ids and fetch times, so the same question gives the same ref.
- [ ] **Step 4: Run** the tests and `python check.py`, then **commit:** `M3: energy totals with direction, results with a ref per number`.

### Task 10: Shares, usage and lowest periods

**Files:** Modify `src/signal380/methods.py`, `src/signal380/analysis.py`; Test `tests/test_methods.py`

**Interfaces:**
- Produces:

```python
def share_of_total(s: Series) -> Outcome                               # keys "<part>:energy", "<part>:share"
def usage_rate(s: Series, capacity_mw: float, basis: str, per: Literal["all", "month"]) -> Outcome
def lowest_periods(s: Series, below: float = 10.0, count: int = 5) -> Outcome
```

- [ ] **Step 1: Write the failing tests** with these real values:

```python
def test_energy_mix():     # 2025: Nuclear 33 %, Fossil Gas 22 %; 2026: Nuclear 13 %, Fossil Gas 33 % (abs=0.5)
def test_mix_note_names_imports():   # note: generation in Belgium, imports not included
def test_nemo_usage():     # 63.2 % in 2025, 60.1 % in 2026; September 2026 lowest at 45 % (abs=0.5)
def test_nemo_lowest():    # 114.75 h from 2026-09-21 07:15 and 75.5 h from 2026-10-28 09:15, Brussels time
def test_a_gap_ends_a_stretch():     # missing values are not "almost no flow"
def test_no_reason_is_given():       # note: "The data gives no reason for these periods."
```

- [ ] **Step 2: Run**, expect failures. **Step 3: Implement.** `usage_rate` uses the absolute flow and puts `basis` ("nominal 1,000 MW") in the notes. `below` is in MW.
- [ ] **Step 4: Run**, then **commit:** `M3: energy mix shares, capacity use and lowest periods`.

### Task 11: Comparisons and events

**Files:** Modify `src/signal380/methods.py`, `src/signal380/analysis.py`; Test `tests/test_methods.py`

**Interfaces:**
- Produces:

```python
def compare_periods(a: Outcome, b: Outcome) -> Outcome      # keys "<key>:difference", "<key>:percent"
def around_event(s: Series, start: datetime, end: datetime) -> Outcome
def similar_events(s: Series, level: float) -> Outcome
def compare_series(many: list[Series]) -> Outcome
```

- [ ] **Step 1: Write the failing tests:**

```python
def test_unequal_periods_are_refused():       # 2025 full year against 2026 to 23 December: message gives the equal dates
def test_percent_of_zero_is_left_out():       # no division by zero; note says why
def test_chooz_days():    # import from France 416, 737, 849, 120, 2421 MW on 15 to 19 December (abs=1)
def test_event_is_compared_with_four_weeks_before():   # says inside or outside the normal spread
def test_only_four_periods_reached_5000():    # all on 7 December 2026; the searched period is in the notes
def test_correlation_needs_20_shared_points():         # and the note "This does not show a cause."
def test_series_without_unit_is_not_combined():
```

- [ ] **Step 2: Run**, expect failures. **Step 3: Implement.** "Normal spread" is the lowest to the highest value of the same weekday and hours in the four weeks before.
- [ ] **Step 4: Run**, then **commit:** `M3: comparisons with equal periods and normal weeks`.

### Task 12: Influence checks and the `analyse` tool

**Files:** Modify `src/signal380/analysis.py`, `src/signal380/mcp_data.py`; Test `tests/test_analysis.py`, `tests/test_mcp.py`

**Interfaces:**
- Consumes: `messages.outages`, `messages.lost_mwh`.
- Produces: tool `analyse(method, data_ids, options) -> Result`; option `influence_of: {name, start, end, message_ids?}` for `around_event` and `compare_periods`; numbers with keys `before:difference`, `other:<unit>`, `largest_effect`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_nuclear_was_lower_before_the_maintenance():   # January to March 2026: 42 % lower than 2025 (abs=0.5)
def test_other_closures_are_listed():                  # DOEL 2, from 2025-12-01
def test_largest_effect_is_capacity_times_hours():
def test_unknown_method_lists_the_known_ones():
async def test_analyse_tool_returns_refs():
```

- [ ] **Step 2: Run**, expect failures. **Step 3: Implement.** "Before" is the stretch from 1 January, or 90 days if shorter, up to the start of the event, against the same dates one year earlier.
- [ ] **Step 4: Run**, then **commit:** `M3: three checks for every influence question`.

### Task 13: Scenarios (M3b)

**Files:**
- Create: `src/signal380/scenarios.py`, `config/outlooks.yaml`, `tests/test_scenarios.py`
- Modify: `src/signal380/readings.py`, `src/signal380/mcp_data.py`

**Interfaces:**
- Produces:

```python
Origin = Literal["planned", "published", "trend", "user"]
Change = Literal["more_generation", "less_generation", "more_demand", "less_demand"]
class Assumption(BaseModel):
    name: str; change: Change; origin: Origin
    message_ids: list[str] = []; outlook_id: str | None = None; ref: str | None = None; mwh: float | None = None
class Effect(BaseModel): sentence: str; at_most: StoredNumber; origin_text: str; warnings: list[str]
class Scenario(BaseModel): target: str; period: str; effects: list[Effect]; could_change: list[str]
def scenario(conn, target: Literal["net_import", "price"], start: date, end: date,
             assumptions: list[Assumption], today: date) -> Scenario
```

- [ ] **Step 1: Write the failing tests:**

```python
def test_cancelled_reactor_stop_2027():   # one assumption with both message ids: at most 10.5 TWh (abs=0.1)
def test_repeated_stop_changes_little():  # planned stop 2027 against the stop of 2026: under 1 TWh
def test_origin_without_its_evidence_is_refused():  # planned without message_ids, published without outlook_id, ...
def test_user_assumption_is_labelled():   # origin_text == "Your assumption"
def test_every_sentence_has_if_and_may():
def test_price_gives_direction_only():    # no "EUR/MWh" anywhere
def test_old_outlook_has_a_warning():     # BCG, 31 May 2025, on 24 December 2026: "older forecast"
def test_no_sum_of_effects():             # the model has no total field; more than six assumptions refused
```

- [ ] **Step 2: Run**, expect failures.
- [ ] **Step 3: Implement.** Directions are a constant table of the four changes for each target; anything else is refused. Sentences are written by code. `outlooks.yaml` holds the two BCG and PwC rows for data centre demand; the owner checks both against the source.
- [ ] **Step 4: Run**, then **commit:** `M3b: what-if scenarios from planned, published, trend or own assumptions`.

---

## M4 Charts, brief and report

### Task 14: Charts

**Files:** Create `src/signal380/plots.py`, `tests/test_plots.py`; Modify `src/signal380/mcp_data.py`

**Interfaces:**
- Consumes: `charts.svg`, `charts.png`, `charts.CATEGORIES`.
- Produces: `spec(series: list[Series], kind: Literal["line", "bar", "share"]) -> dict[str, Any]`; tool `plot(data_ids, kind) ->` picture, caption, table and `chart_id`.

- [ ] **Step 1: Read the dataviz skill**, then **write the failing tests:**

```python
def test_same_unit_shares_one_axis():
def test_different_units_give_two_panels():       # never two y scales on one panel
def test_every_point_is_a_row_value():
def test_long_series_are_shown_per_day():         # over 1,000 points: daily average, caption says so
def test_caption_names_source_period_and_gaps():
def test_more_than_six_series_are_refused():
async def test_plot_returns_a_png_and_text():
```

- [ ] **Step 2: Run**, expect failures. **Step 3: Implement.** Fuel types beyond the five largest are grouped as "Other".
- [ ] **Step 4: Look at three charts** (flows by month, energy mix, two panels) before calling it done. Check that the picture is visible in Claude Desktop.
- [ ] **Step 5: Commit:** `M4: charts from stored rows`.

### Task 15: `make_brief`

**Files:**
- Create: `src/signal380/brief.py`, `src/signal380/mcp_briefing.py`, `tests/test_brief.py`
- Modify: `src/signal380/checker.py` (make `_numbers_backed` public as `numbers_backed`), `src/signal380/mcp_server.py`

**Interfaces:**
- Produces:

```python
Section = Literal["What changed", "Why it matters", "What comes next", "What we could not find"]
class Line(BaseModel):
    text: str; ref: str; section: Section
    label: Literal["fact", "interpretation", "influence", "scenario"]
class Brief(BaseModel): text: str; kept: int; dropped: list[Dropped]
class Dropped(BaseModel): text: str; why: str
def make_brief(conn, title: str, lines: list[Line], not_found: list[str], today: date) -> Brief
```

- [ ] **Step 1: Write the failing tests:**

```python
def test_a_right_number_is_kept():          # "Belgium imported 14.6 TWh from France"
def test_a_wrong_number_is_dropped():       # 58.6 TWh: why names the number
def test_unknown_ref_is_dropped():
def test_code_writes_value_unit_period_and_link():   # after each line, from the database
def test_influence_needs_the_three_checks():
def test_cause_words_are_dropped():         # because of, caused by, due to, led to, on lines without a source quote
def test_future_date_needs_a_scenario():    # label fact with a date after today: dropped
def test_scenario_text_is_the_stored_sentence():     # the assistant's wording is replaced
def test_nothing_left_says_no_suitable_data():
def test_sections_keep_their_order():
```

- [ ] **Step 2: Run**, expect failures. **Step 3: Implement.** Scenario lines appear under "Possible, not certain". Quotes from documents come with M6; until then a line without a `res:` ref is dropped.
- [ ] **Step 4: Run** `python check.py`, then **commit:** `M4: brief from checked statements only`.

### Task 16: `make_report`

**Files:** Modify `src/signal380/brief.py`, `src/signal380/mcp_briefing.py`; Test `tests/test_brief.py`

**Interfaces:**
- Produces: `make_report(conn, title, sections: list[ReportSection], out_dir: Path, today: date) -> Report`; `ReportSection(heading: Heading, lines: list[Line], table_refs: list[str], chart_ids: list[str])`; `Report(file_name: str, kept: int, dropped: list[Dropped])`. `Heading` is one of: Summary, Key figures, Comparison, Notable periods, Data and method, What we could not find.

- [ ] **Step 1: Write the failing tests:** the file name is made by code (`2026-12-24-nemo-link-3fa2.html`) and a title `../../x` stays inside `out_dir`; `<script>` in a title or a source text appears as text; the file has no external address except source links; charts are inline SVG with their data table; "Data and method" lists dataset, period, fetch time and licence for every ref; a report with ENTSO-E values holds the sentence from `docs/sources.md`; an empty section is left out.
- [ ] **Step 2: Run**, expect failures. **Step 3: Implement.** One HTML file with styles inside, light and dark mode, printable.
- [ ] **Step 4: Build the Nemo Link report** from live data and look at it in the browser.
- [ ] **Step 5: Commit:** `M4: report as one HTML file`.

### Task 17: Check in Claude Desktop, then stop

**Files:** Create `docs/m4-review.md`

- [ ] **Step 1: Run** `python check.py --push` (without pushing). Expected: all `ok`, coverage floors met.
- [ ] **Step 2: Ask these eight questions** in Claude Desktop and write per question in `docs/m4-review.md`: tools called, right or wrong numbers, wrong dataset or method, unsupported additions, seconds.
  1. What is the total electricity import from France in 2026?
  2. Make a performance report of Nemo Link: 2025 and 2026, a comparison, and the lowest use in 2026.
  3. Belgian nuclear plants were in maintenance this year. How did that influence the energy mix?
  4. What happened on 7 December around 17:00, and has it happened before?
  5. Can Belgian net imports fall next year?
  6. How could new data centres influence the grid and the electricity price?
  7. What was yesterday's day-ahead price? (once with and once without the token)
  8. What is the gas price today? (expected: no suitable data)
- [ ] **Step 3: Commit:** `M4: review notes`.
- [ ] **Step 4: Stop.** The owner asks their own questions for a few days and decides whether to continue. Only then write the plan for M5 to M8.
