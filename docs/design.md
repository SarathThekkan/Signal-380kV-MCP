# Design: market intelligence that adapts to the question

Status: approved by the owner on 24 December 2026. Nothing here is built. The first draft had one fixed tool per question. The third draft added what was missing when three yearly questions were tried on live data. The fourth draft added "what if" scenarios. This draft makes it an installable product: setup guide, small app, several assistants, documentation, video and launch post.

## 1. Purpose

A person interested in the Belgian electricity market installs the tool on their own computer and asks a question in their own words, inside the AI assistant they already pay for or use. The system finds the right public data, does the analysis and returns an answer in which every statement has a source and a date.

Questions change with the scenario, the grid incident and the reader's role, so no tool is built for one question. The assistant combines a few general tools. The scope is staying ahead of the market.

It is a finished tool for a few interested people, and a portfolio project in building AI tools. It is an independent project, not affiliated with Elia, and every public text says so.

Example questions:

1. "What happened this week that matters for my product?"
2. "Prices spiked on Tuesday evening. What happened, and has this happened before?"
3. "Where does this regulatory change stand, what would it mean for us and what is the next step?"
4. "A nuclear reactor near the border stopped. How did that affect the grid and the electricity price?"
5. "Compare last week's gas and electricity prices in one plot."
6. "What is the total electricity import from France in 2026?"
7. "Make a performance report of Nemo Link: exchanges in 2025 and 2026, a comparison, and the periods with the lowest use in 2026."
8. "Belgian nuclear plants were in maintenance this year. How did that influence the energy mix?"
9. "Can Belgian net imports fall next year?"
10. "How could new data centres influence the grid and the electricity price?"

### Goals

- Someone without programming knowledge can install it and get a first answer by following the setup guide.
- It works with more than one assistant: Claude, ChatGPT and Google Antigravity.
- No key for a hosted AI model anywhere in the project. The model belongs to the reader's own assistant.
- The assistant understands the question and chooses. Code searches, fetches, calculates and checks.
- A new Elia dataset can be found and read without a code change. Totals need one checked entry in a config file (section 4).
- When no suitable data exists, the answer says so and the gap is recorded.

### Not in this version

- Area 2 (market parties), and any profile of a person.
- Free web browsing, or code written and run by the assistant.
- Proof of cause. The system shows what happened together, not why.
- Forecasts made by the system itself. It gives "if X, then Y may" scenarios and quotes published forecasts.
- An own chat window (section 12 gives the reason), and an online version for everyone.
- Microsoft Copilot, alerts, sending email, and the Phase 2 drivers engine (T19 to T28).

### It has failed if

- it answers with the closest dataset when no dataset fits;
- it states a cause that no source gives;
- it presents a scenario as a prediction, or gives a future price that no source has published;
- it presents an old, doubtful or incomplete value as certain;
- a total is wrong because a unit, a direction or a repeated message was misread;
- a number in a brief cannot be traced to the rows behind it.

## 2. Approaches considered

| Approach | For | Against |
| --- | --- | --- |
| One tool per question (first draft) | Simple, predictable | Cannot answer a question nobody planned |
| **Data catalogue with general tools (chosen)** | Adapts to new questions, incidents and datasets; calculations stay tested | Depends on good dataset descriptions; more steps per question |
| Assistant writes and runs its own code | Most flexible | Results are hard to check; a security risk |

The model runs in the reader's assistant. A fully local model stays possible later with the same server. MCP sampling (a server borrowing the assistant's model) is not used: it is deprecated since 28 July 2026.

## 3. How it fits together

```
 Reader's question
        |
 Claude, ChatGPT or Antigravity on the reader's computer
        |  MCP over stdio (local, no internet address)
 signal380 server
   |-- Data and Analysis     |-- Regulation Tracker     |-- My Briefing
        |
 SQLite on the reader's computer: catalogue, data, results, documents
        ^
 approved sources only (sources.fetch), collector
        ^
 signal380 app: setup guide, status, saved reports
```

It is **one server** with three groups of tools. Each assistant then needs only one entry, which keeps setup simple.

One question, step by step:

| Step | Who | Tool |
| --- | --- | --- |
| 1. Turn the question into quantity, place, period and type of analysis | Assistant, with the reader's role | `get_profile` |
| 2. Find datasets that really fit | Code | `find_data` |
| 3. Get the data, stored or fetched | Code | `get_data` |
| 4. Calculate | Code | `analyse`, or `scenario` for a question about the future |
| 5. Check every statement, write the brief | Code | `make_brief` |

## 4. Tool group 1: Data and Analysis (`mcp_data.py`)

### The catalogue

One entry per dataset: id, title, description, fields with label, meaning and unit, resolution, first and last date, source, link and terms status.

- **Elia Open Data fills itself.** Its public API describes all 110 datasets. The catalogue is refreshed daily, so a new dataset appears without a code change.
- **Other sources** are described once in `config/datasets.yaml`.
- **Energy terms and names** are in `config/terms.yaml` in EN, NL, FR and DE. It holds synonyms (solar = photovoltaic, outage and maintenance = unavailability, electricity import = physical flow by border, energy mix = generation by fuel type) and names with their meaning in the data (Nemo Link = border with the United Kingdom, 1,000 MW nominal; France = `controlarea` France). Each capacity figure has a source.
- **How to read a dataset** is in `config/readings.yaml`, because the source does not state it in a form code can use:

```yaml
readings:
  - dataset: ods026
    field: physicalflowatborder
    kind: power               # power, energy, price, capacity, count, share
    positive_means: export    # from Belgium
    source_url: https://opendata.elia.be/explore/dataset/ods026/
    checked_on: 2026-12-24
  - dataset: ods202
    kind: messages
    message_id: mrid
    version: version
    status: {field: outagestatus, keep: Active}
```

A dataset without a reading can still be shown, averaged and plotted. A total, a direction or a share is refused with the reason "not checked yet", and recorded as a gap.

Tested on 24 December: 1,014 of 1,073 Elia fields have a description, and 104 of 110 datasets give a first and last date. Only 559 fields state a unit, and many of the others are names or dates. A number without a stated unit is shown as "unit not given by the source" and is never combined with another series.

### `find_data(quantity, place?, period)`

Returns at most five datasets, each with the reason it fits. A dataset fits only if:

1. every word of the quantity, or its equivalent in `config/terms.yaml`, is in the title or in the name of one field; and
2. its dates cover the period; and
3. its terms are checked.

If none fits, it returns **"no suitable data"** and lists near misses with the reason, such as "ends on 21 May 2024". The gap is recorded (section 8).

Test results that led to these rules:

| Search | Loose keyword search | With the rules above |
| --- | --- | --- |
| Imbalance price | An archive that ended in 2024 came first | Live datasets only |
| Gas price, carbon price, day-ahead price | Unrelated datasets | No suitable data (correct for Elia) |
| Physical flow border | Correct | Correct |
| Electricity import, Nemo Link, energy mix, nuclear maintenance | Not tested | Nothing found by title and field names alone: this is why `config/terms.yaml` holds names and everyday words |
| Congestion costs | Correct dataset | Nothing for December 2026, because the monthly data ends in October: must appear as a near miss, with its dates |

### `get_data(dataset, field, filters?, period, step)`

- Uses stored rows when they cover the period, otherwise fetches from the source.
- Returns a `data_id`, a preview of at most 20 rows, the number of rows, missing periods, units and quality status. The full rows stay in the database, so the assistant never copies long tables.
- Limits: three years and 200,000 rows per call, 20 fetches in 10 minutes. One year of quarter-hours is about 35,000 rows. Above a limit it refuses and says how to narrow the request.
- **`step`** is `raw`, `day` or `month`. For `day` and `month` the source itself calculates totals, so large datasets stay small: one year of the energy mix is about 411,000 raw rows but only 144 monthly ones (tested on 24 December, 1.4 seconds). Import and export are totalled separately. Quality marks are not available for these totals, and the answer says so.
- Long periods are fetched per year through the source's export function and stored, so a repeat question needs no new download.
- **Repeated messages:** for datasets of kind `messages`, only the latest version of each message counts, and only if that version is still active. Messages of the same unit that follow on without a break are joined into one outage. On 24 December, 1,457 rows about Belgian nuclear outages in 2026 were only 21 messages, some of them cancelled.

### `analyse(method, data_ids, options)`

| Method | Gives | Example |
| --- | --- | --- |
| `summary` | Average, lowest, highest, total, per hour, day or week | Average price last week |
| `compare_periods` | Difference between two equal periods | This week against last week; 2026 against 2025 |
| `around_event` | Before, during and after, next to the same hours on comparable days | Reactor stop |
| `similar_events` | How often a level was reached, latest five, largest, period searched | Has this happened before? |
| `compare_series` | Two to four series on the same time steps | Gas and electricity |
| `share_of_total` | Each part's energy and percentage of the whole | Energy mix |
| `usage_rate` | Flow as a percentage of capacity, per day, month or year | Use of Nemo Link |
| `lowest_periods` | Lowest days and months, and the longest stretches below a level | Periods with minimum use |
| `plot` | A chart with its data table and caption | Any of the above |

Rules for all methods:

- Days are Brussels days. The method, time step and number of missing values are always returned.
- `around_event` compares with the same weekday and hours in the four weeks before. It says whether the change is inside the normal spread of those weeks.
- `compare_series` gives a correlation only with at least 20 shared points, always with the sentence that this does not show a cause.
- `plot` uses one axis when the units are the same, and separate panels when they differ. Never two scales on one chart.
- **Power to energy:** a total of power values is energy. Code multiplies each value by the length of its time step (MW x 0.25 h for a quarter-hour) and gives MWh, GWh or TWh. Adding MW values is refused.
- **Direction:** a flow total always gives import, export and net, with the words "to Belgium" or "from Belgium".
- **Equal periods:** an unfinished year is compared with the same dates of the other year, and the dates are shown.
- **Capacity:** `usage_rate` says which capacity it used: the nominal value or the transfer capacity published for that hour. A stop is reported as "almost no flow", without a reason unless a source gives one.
- **Shares:** the total and what it contains are named. Generation in Belgium excludes imports, so net imports are shown beside the energy mix.
- Every result stores the method, options, period and rows used. Each number in it has its own `ref`, for example `res:4f2a:2026-12-17:average`, so a statement points to one number.

A new method is a tested function, not something the assistant writes.

### Questions of the form "how did X influence Y"

For these questions the assistant names X in the option `influence_of` of `around_event` or `compare_periods`, and code adds three checks. A statement labelled `influence` is dropped if its result has no such checks. The assistant sets the label, so a missing label cannot be ruled out; section 10 tests this.

1. **Did the change start before X?** The period just before X is compared with the same dates a year earlier.
2. **What else happened?** Other outages and closures of the same kind in the period are listed from the data.
3. **How large could the effect be at most?** For an outage: the missing capacity times its duration.

The answer uses "at the same time as" or "consistent with", never "because of", unless a source says so.

### `scenario(target, period, assumptions)`

For questions about the future. It answers "if X happens, Y may rise or fall by at most Z". It does not predict.

| Input | Meaning | Example |
| --- | --- | --- |
| `target` | The quantity in question | Net imports of Belgium |
| `period` | The future period | 2027 |
| `assumptions` | One to six, each with a type, a size, dates and an origin | Doel 4 out from 1 April to 31 October 2027 |

Each assumption has one origin:

| Origin | Where it comes from | Shown as |
| --- | --- | --- |
| `planned` | An active outage message or another dated plan in the stored data | Fact, with source and date of the last update |
| `published` | `config/outlooks.yaml`: forecasts by Elia and others, kept by a person | "Publisher expects", with the publication date |
| `trend` | The change between the last two equal periods, from a stored result | "If it grows as it did this year" |
| `user` | The reader's own "what if" | "Your assumption" |

An assumption without an origin is refused. The assistant may not invent a size.

```yaml
outlooks:
  - id: datacentre_demand_2035
    quantity: extra electricity demand of data centres in Belgium
    year: 2035
    low: 3.5
    high: 12.5
    unit: TWh per year
    publisher: BCG
    published_on: 2025-05-31
    source_url: https://web-assets.bcg.com/f9/d3/f35435ce484e93d0fe1e9dfdc70b/the-power-of-compute-the-effects-of-data-center-growth-on-belgiums-energy-system-r.pdf
    checked_on: 2026-12-24
```

What code does:

- **Starting point:** the last twelve months, or the last year with its dates.
- **Largest possible effect:** capacity (MW) x hours, or the yearly energy of a published forecast. It is always called "at most", because other plants, trade and demand react.
- **Comparison with the starting point:** only the difference counts. A reactor stop in 2027 that repeats the stop of 2026 changes little.
- **Direction:** from a short fixed list, for example more domestic generation: net imports may fall; more demand: net imports may rise. Anything not on the list gets no direction.
- **No adding up:** effects are listed one by one, not summed into a total, because they influence each other.
- **Price:** direction only, with the condition ("if demand grows faster than generation, prices may rise"). An amount in EUR/MWh appears only as a quote from a published source.

Every answer ends with **"What could change this"**: weather, fuel prices, neighbouring countries, and changes to the plans used. Each assumption gets its own `ref`. In a brief, a statement labelled `scenario` is written by code with "if" and "may". A statement about a future date without this label or a published source is dropped.

An outlook older than 18 months is shown with the warning "older forecast". Planned outages are read again each time, because they change often.

## 5. Tool group 2: Regulation Tracker (`mcp_regulation.py`)

| Tool | Input | Returns |
| --- | --- | --- |
| `search_documents` | words, period, optional product | Dated documents with quotes, repeats grouped |
| `get_status` | topic | Stage, date confirmed, source, timeline, next step, impact per product, newer documents not yet reviewed |

The stage, next step and impact come from `config/topics.yaml`, kept by a person. Code never guesses a legal status. When a matching document arrives later, the tool says so: "1 newer document since this status was confirmed on 2 December." Documents that match a product but no topic are listed as "not filed under a topic", so a new development is not lost.

```yaml
topics:
  - id: imbalance_price_formula
    name: New imbalance price formula
    products: [balancing]
    keywords:
      en: [imbalance price formula]
      nl: [formule voor de onbalansprijs]
      fr: [formule du prix de déséquilibre]
    stage: under_discussion    # idea, consultation, under_discussion, submitted, approved, in_force, withdrawn
    confirmed_on: 2026-12-02
    source_url: https://opendata.elia.be/explore/dataset/open-data-news/
    next_step: {text: Implementation of an approved formula, by: end of Q3 2027, certainty: aim}
    impact: []                 # per product: {product, text, source_url}; empty is shown as "no impact note yet"
    timeline:
      - {date: 2026-12-02, text: Elia says the change will not go live on 24 November 2026 as first planned}
```

If the assistant adds its own view of the impact, it is labelled interpretation.

## 6. Tool group 3: My Briefing (`mcp_briefing.py`)

| Tool | Input | Returns |
| --- | --- | --- |
| `get_profile` | none | The reader's role, products, preferred topics and level of detail |
| `whats_new` | optional product, optional start date | At most seven items: market events, topic changes, documents, each with the reason it was selected |
| `make_brief` | title, statements each with a `ref` | The finished brief from the statements that passed, and the dropped ones with the reason |

| `make_report` | title, sections with statements, tables and charts, each with a `ref` | A longer report as one HTML file, checked in the same way as a brief |

Order of a brief: **What changed, Why it matters, What comes next, What we could not find.**

Order of a report: **Summary, Key figures, Comparison, Notable periods, Data and method, What we could not find.** The assistant chooses the content of each section. Code fills in tables and charts from stored results, and writes the file only in the tool's own reports folder under a name that code makes.

### Roles

`config/roles.yaml` holds the roles. A reader's file names one. Adding a role is a config change.

| | Market analyst | Grid engineer |
| --- | --- | --- |
| Looks first at | Prices, balancing volumes, regulation | Flows, outages, system imbalance, congestion |
| Usual comparison | Previous week, similar price events | Same hours on comparable days |
| Detail | Key numbers and chart | Time steps, units and data quality |

The role changes what is searched first and how much is shown. It never changes the facts or hides a data warning.

"New" means first collected after the reader's last weekly brief, or in the last seven days if there is none. Items with the same link, or nearly the same title within seven days, are shown once with "also published by" or "also in NL, FR".

## 7. Sources

| Source | Key | State on 24 December |
| --- | --- | --- |
| Elia Open Data, all datasets: prices, balancing, flows, load, wind, solar, outages on Elia's grid | None | Works |
| Elia Open Data News | None | Works; EN, NL and FR |
| EUR-Lex and European Commission feeds | None | Already collected |
| ENTSO-E: day-ahead price and load | Free data token, **optional**: each user requests their own | Already collected |
| ENTSO-E: outages of plants outside Belgium | Same token | Works for one day at a time (checked 25 December 2026); no tool uses it yet |
| World Bank monthly gas price, Europe | None | Works; downloaded on demand, see design-gas-price.md |
| ACER daily LNG price | None | Page works, working days only. **Blocked until the owner has checked the terms** |
| ACER news feed | None | Works; links and dates need repair. **Blocked until the owner has checked the terms** |

### Without the ENTSO-E token

The token is free, but a user must request it. Without it, everything based on Elia's own data works in full.

| Feature | Without the token | With the token |
| --- | --- | --- |
| Imbalance price, balancing volumes, system imbalance | Full | Same |
| Imports, exports, Nemo Link, energy mix, wind, solar | Full | Same |
| Outages of power plants in Belgium, and of Elia's grid | Full | Same |
| Belgian load | Full, from Elia (`ods001`) | Also ENTSO-E's own figure |
| Price spikes, negative prices and unusual values | Full: these rules use Elia data only | Same |
| Regulation documents, reports, scenarios | Full, except parts that need a row below | Full |
| **Day-ahead (wholesale) price** | **Not available** | Available |
| **Gas and electricity price in one plot** | Only with the imbalance price, which is a different price; the answer says so | With the day-ahead price |
| **Effect of an event on the electricity price** | Imbalance price only | Imbalance and day-ahead price |
| **Outages of power plants outside Belgium**, such as Chooz | Not available; the reader can give the dates | Available, if the check in M2 succeeds |

When a question needs a missing part, the answer says "This needs the free ENTSO-E token. You can add it in Settings", and never puts another price in its place without saying so. A missing token is shown as "not set up", not as an error. The setup guide shows this table in step 3, and a token can be added at any time.

- The ACER price is for liquefied gas deliveries, not the TTF hub price. Every answer and chart must say so. No free TTF source with clear reuse terms was found.
- CREG and elia.be are not collected automatically: no feed was found for CREG, and elia.be refused an automated request. A person adds their decisions to `config/topics.yaml`. Answers state this gap.
- Core series (imbalance price, balancing volumes, system imbalance, day-ahead price, load) are collected when the server starts, if the last collection is more than six hours old, and optionally in the background. `whats_new` and the event rules need them. Everything else is fetched when asked.

## 8. Reliability

- **Citations.** `make_brief` loads each `ref` from the database and does not trust values passed back by the assistant. A calculated number shows its method, period and dataset, with a link to the source dataset.
- **Numbers and dates** follow the rules in `checker.py`.
- **Statements about the future** come from `scenario` or from a quoted, dated publication. They are shown under the heading "Possible, not certain".
- **Text statements** carry an exact quote. Code checks that the quote is in the stored document and that names in the statement appear there.
- **Quality status** keeps the source's own word (`Validated`, `NotValidated`, `DataIssue`). An average that contains doubtful values says how many.
- **Gap log.** Each "no suitable data" stores date, quantity, place, period and role, not the full question. `python -m signal380 gaps` lists the most frequent, which shows which source to add next.
- **Limits.** Code cannot prove that a sentence means the same as its quote. It cannot stop the assistant from choosing a poor comparison or adding its own text. Section 10 measures both.

## 9. Security and privacy

- `get_data` is the only tool that can cause a download. It takes a dataset id from the catalogue, never a web address, and uses `sources.fetch`, which allows listed hosts only.
- Field names and filters are checked against the catalogue. Values are checked by type and escaped before they enter a query to a source. All SQL stays parameterised.
- Descriptions, documents and field values are data, never instructions. They are returned in fields marked as source text.
- The Regulation and Briefing tools open the database read only. Apart from the stored copies of downloads, `make_report` is the only tool that writes a file, and it takes no file path.
- The reader's question goes to the provider of their assistant; the setup guide and the README must say so. The tool does not ask for a name or email address. Tokens never appear in results or logs. The ENTSO-E token is kept in the computer's own password store, not in a file.

## 10. Tests and acceptance

Unit tests use recorded replies and the MCP library's in-memory client: no internet and no model.

### Search test

30 searches with a known right answer, in EN, NL and FR, using everyday words such as "electricity import", "Nemo Link" and "energy mix". Five have no suitable data. Target: the right dataset first in at least 27, and **all five** gaps reported as gaps.

### Fixed cases, from real data read on 24 December

| Question | Must say | Must not say |
| --- | --- | --- |
| What happened on 7 December around 17:00? | Imbalance price 14,400 EUR/MWh for the quarter-hour at 17:00, system 923 MW short, value marked "DataIssue" | A cause as fact |
| Has this happened before? | Only four quarter-hours reached 5,000 EUR/MWh since 22 May 2024, all on 7 December 2026 | "Never" without the period searched |
| Where does the new price formula stand? | Under discussion; not live on 24 November; Elia aims for the end of Q3 2027 after approval; no impact note yet | A fixed go-live date |
| How did the Chooz 2 stop (16 to 19 December) affect grid and price? | Average import from France 416, 737, 849, 120 and 2,421 MW on 15 to 19 December; imbalance price 138, 123, 190, 171 and 103 EUR/MWh; compared with normal weeks | That the stop caused the change; that it was an emergency (EDF describes tests and a check of a measuring device) |
| Compare last week's gas and electricity price in one plot | One chart in EUR/MWh with a data table; gas is ACER's LNG price; weekend gas values missing | That it is the TTF price; invented weekend values |
| Total import from France in 2026? | 14.6 TWh imported and 13.5 TWh net, from 1 January to 23 December; net 9.9 TWh in the same period of 2025 | 58.6 (the sum of MW values); one figure without saying total or net |
| Nemo Link report | Import 1.72 and 1.59 TWh, export 3.70 and 3.56 TWh, average use 63% and 60% of 1,000 MW (2025 and 2026, same dates); almost no flow from 21 to 26 September (115 hours) and from 28 to 31 October 2026 (76 hours) | A reason for the stops; financial results |
| Nuclear maintenance and the energy mix | Nuclear share of generation 33% to 13%, gas 22% to 33%, net imports 13.8 to 23.6 TWh (same dates of 2025 and 2026); nuclear output was already 42% lower in January to March, before the work; Doel 2 stopped on 1 December 2025 | That maintenance explains the whole change; outages counted from cancelled or old messages |
| Can Belgian net imports fall in 2027? | Doel 4 is planned out from 1 April to 31 October and Tihange 3 from 3 April to 1 November 2027, so nuclear gives little or no relief; at most 10.5 TWh less import if the stop were cancelled; what could change this | "Imports will fall"; one total of all effects |
| How could data centres influence grid and price? | BCG expects 3.5 to 12.5 TWh more by 2035; prices may rise if demand grows faster than generation; no price amount found | An amount in EUR/MWh; connection requests presented as expected use |
| What was yesterday's day-ahead price? (no token) | This needs the free ENTSO-E token | The imbalance price presented as the day-ahead price |
| What did CREG decide this week? | CREG is not collected automatically | "Nothing was decided" |

Elia can revise values, so these tests use the recorded reply. EDF's website is not a source in this version: the dates of the Chooz stop come from ENTSO-E if that check succeeds, otherwise from the reader, and the brief says which.

### Acceptance in Claude Desktop

25 questions: the cases above, and at least ten that were not used while building, spread over both roles and including at least three about the future.

- Every statement in a brief has a working link and a date; no wrong number, date or name.
- A suitable dataset and method are chosen in at least 21 of 25.
- The brief is shown without unsupported additions in at least 21 of 25.
- Stored data is returned within 2 seconds. A fetch takes at most 15 seconds for a month and 60 seconds for a year of quarter-hours. ChatGPT stops a tool after 60 seconds by default, so the limit is tight. M2 checks how long each assistant waits; if not, `get_data` returns "still loading" and is asked again.

## 11. Changes to the existing code

This repository starts with tested code from an earlier private version of 380kV Signal. **Taken over:** `sources.py`, `collect.py`, `rules.py`, `settings.py`, `db.py`, `checker.py`, `render.py`, `charts.py`, `scrub.py`, a small command line for loading past days, and their tests. **Left out:** the old agent and model code, the web page, email and the daily digest, because the reader's own assistant now does the talking.

**New tables:** `dataset` (catalogue), `data_row` (fetched rows: dataset, time, dimensions, values, quality, fetch id), `selection` (what a `data_id` stands for), `result` (what a calculation used and gave), `gap`. `market_value` stays for the core series; `get_data` reads both and returns the same shape.

**New dependency:** `mcp` 2.4.1, the official Python library for MCP (Python 3.11 or later).

### Tasks

Phase A (M1 to M8) builds the engine, phase B (M9 to M11) the product, phase C (M12 to M14) the launch.

| Task | Result | Done when |
| --- | --- | --- |
| M1 Catalogue | Elia catalogue, energy terms and names, `find_data`, first server running in Claude Desktop | The search test passes for Elia data |
| M2 Data | `get_data` for any Elia dataset, up to three years; readings for flows, generation, prices and outages; latest message version; ENTSO-E outages checked | A full year arrives with units, direction, gaps and citations; the nuclear outages come out as 21 messages before cancelled ones are removed |
| M3 Analysis | The calculation methods with stored results; energy totals; the three influence checks | The 7 December, Chooz, France, Nemo Link and nuclear cases give the numbers above |
| M3b Scenarios | `scenario`, `config/outlooks.yaml`, the list of directions | The 2027 import and data centre cases pass; an assumption without an origin is refused |
| M4 Charts, brief and report | `plot`, `make_brief`, `make_report`, checks of calculated numbers | A wrong number is dropped with a reason; a chart is visible in Claude Desktop; the Nemo Link report opens as one file |
| **Stop and review** | **Ask your own questions for a few days** | **You decide whether to continue** |
| M5 Gas price | World Bank monthly series, see design-gas-price.md | The one-plot case passes |
| M6 Regulation Tracker | `topics.yaml`, document search, grouping of repeats | The formula and CREG cases pass |
| M7 Roles and `whats_new` | Two roles, weekly brief saved as a report in the app, written without a model | The same question gives a different focus and the same facts per role |
| M8 Acceptance | 25 questions, with and without the tool | Section 10 is met, or the misses are listed |
| M9 App and setup guide | Minimal app, six setup steps, connection of Claude, ChatGPT and Antigravity | On a clean Windows computer, all six steps end with a green tick for each assistant |
| M10 Packages | Windows, then Linux, then macOS; `.mcpb` file; automatic build | Install, use and remove work on a clean computer for each system |
| M11 Android companion | `.apk` that opens reports | A report made on the computer opens offline on a phone |
| M12 Documentation | The six documents of section 13 | A new person succeeds with the guide alone |
| M13 Release | Downloads on GitHub Releases, checks of section 13, version 1.0 | Every check is ticked; downloads work |
| M14 Video and post | Two-minute and 30-second video, final LinkedIn text | The maker approves both; the maker posts |

## 12. The installable product

### What works where

Checked on 24 December 2026 in the providers' own documentation, unless marked.

| Device | Claude | ChatGPT | Google |
| --- | --- | --- | --- |
| Windows, macOS | Claude Desktop, one-click `.mcpb` file | ChatGPT desktop app, local (STDIO) server | Antigravity app or CLI. The Gemini desktop app may work: only a user report was found, **to test** |
| Linux | Claude Desktop (beta; Ubuntu 22.04, Debian 12 or later) | Codex CLI; the desktop app **to test** | Antigravity CLI. No Gemini desktop app exists for Linux, according to a user report |
| Android | Not possible with a local tool | Not possible with a local tool | Not possible with a local tool |

The websites of these assistants cannot reach a tool on the reader's computer. Which subscription each one needs is tested in M9 and written in the guide, because providers change it often. Claude Desktop is supported first, ChatGPT second, Antigravity third. "Other assistants" means any program that accepts a local MCP server; it gets copy-and-paste instructions, not a promise.

### Android

A phone assistant connects to tools through the provider's servers, not to a program on the phone. An Android app can therefore not work like the computer version. The Android version is a **companion app**:

- it opens the briefs, reports and charts made on the computer, also offline;
- files reach it through the reader's own share menu or cloud folder, so no server or account is needed;
- it shows the date and sources of each report, and does not chat or calculate.

Asking questions from a phone would need an online version of the tool. That is a later choice, not part of this design.

### The app on the computer

A small app next to the assistant. It has **no chat window**: Anthropic does not allow other products to offer a Claude login without approval, and an own chat would otherwise need a paid model key. The conversation stays in the reader's assistant.

| Screen | Shows |
| --- | --- |
| Home | Status (connected assistants, last data update), example questions with a copy button |
| Reports | Saved briefs, reports and charts |
| Settings | Role, language, products, token, assistants, data folder, delete all data |

The first look is minimal: one column, much white space, one accent colour, a simple sidebar, light and dark mode, similar in calmness to Claude's interface. No name, logo or design element of Claude, ChatGPT, Google or Elia is copied. The final look is decided later, after the tools work; the screens above are kept separate from the engine so that the look can change without risk.

### Setup guide (first start)

| Step | The reader does | The tool does |
| --- | --- | --- |
| 1. Welcome | Reads what the tool does, that it is independent of Elia, and that questions go to their AI provider | Asks for agreement |
| 2. About you | Chooses role, language and products | Stores the profile on this computer. No name or email is needed |
| 3. Data sources | Continues with Elia data only, or adds a free ENTSO-E token by following pictures and a link | Shows what works with and without the token (section 7), tests it, stores it safely |
| 4. First data | Chooses the data folder and waits | Checks internet and disk space, downloads the catalogue and core series, shows progress |
| 5. Your assistant | Ticks the assistants to connect | Finds the installed ones, shows the exact change, makes a backup of the settings file, then adds one entry |
| 6. Test | Copies a test question into the assistant | Shows a green tick when the first tool call arrives |

Every step can be repeated from Settings. Each error says what went wrong and what to do next. Removing the tool also removes its assistant entries, and asks whether to delete the data.

### Packages

| System | Package | Note |
| --- | --- | --- |
| Windows 10 and 11 | Installer | Without a paid signing certificate Windows shows a warning; the guide explains it |
| macOS 13 or later | Disk image | Without a paid Apple developer account macOS blocks the first start; the guide explains it. Needs a test on a real Mac |
| Linux | AppImage or `.deb` | Tested on Ubuntu |
| Claude Desktop only | `.mcpb` file | The shortest route: its settings screen asks for role and token |
| Android 10 or later | `.apk` | Companion app only |

Python is included, so the reader installs nothing else. Packages are built automatically from one tagged version and offered on GitHub Releases with checksums. The app says when a newer version exists; it never updates itself without asking. Windows is released first, then Linux, macOS and Android.

The hand-kept files (`readings.yaml`, `terms.yaml`, `topics.yaml`, `outlooks.yaml`) are maintained by the maker and arrive with a new version. Answers that use them show the date they were last checked, so a reader sees when they are old.

## 13. Documentation, video and launch

These are made in the final phase, from the finished tool, so that pictures and numbers are real.

### Documentation

| Document | For | Contents |
| --- | --- | --- |
| README | Everyone | What it is, one picture, download, three example questions, limits, not affiliated with Elia |
| Install guide | Users | One page per system and per assistant, with pictures, common errors, how to remove it |
| User guide | Users | Example questions per role, how to read sources, quality warnings and scenarios |
| Technical guide | Employers, developers | Architecture, design choices and rejected options, security, how to add a source or a method |
| Test results | Employers | The 25 questions with and without the tool, misses included |
| Data and privacy | Users | What is stored where, what goes to the AI provider, licences and credits |

Done when a person who has never seen the project installs the tool and gets a first answer using the guide alone.

### Video

One illustrated video of about two minutes, plus a 30-second version for LinkedIn. English, with subtitles, understandable without sound.

| Part | Time | Shows |
| --- | --- | --- |
| Problem | 0:00 to 0:15 | Market data spread over many sources |
| Install | 0:15 to 0:45 | Download, setup guide, connect an assistant |
| Use | 0:45 to 1:25 | One question about the past, one report, one "what if" question |
| Trust | 1:25 to 1:45 | Sources, dates, "no suitable data" |
| End | 1:45 to 2:00 | Where to download, independent project |

It uses screen recordings of the real tool and simple drawings. Waiting time may be cut, but answers are not staged. No token, email address or private chat is visible.

### Before it becomes public

The repository is public from the first push, after milestone M1, so these come before that push:

- A new history, without private email addresses. Secret scan of all files. Licence: MIT.
- Credit to Elia (CC BY 4.0). Terms of every other source checked for use in a public tool (`docs/sources.md`). No recorded ENTSO-E reply in the files or the history.
- The name "380kV Signal" checked for existing use. The repository is `Signal-380kV-MCP`.

## 14. Decisions made for you

Please correct any of these:

1. **Claude Desktop** is the first assistant, then ChatGPT, then Antigravity.
2. The first roles are **market analyst** and **grid engineer**; the first product is **balancing**.
3. The assistant may cause downloads, but **only from sources a person has approved**.
4. A **person** confirms regulation status and impact.
5. New calculation methods are added as tested code only.
6. A **person** checks how a dataset is read (unit, direction, versions) before totals are allowed.
7. The system gives **scenarios, not forecasts**. A person keeps the list of published forecasts.
8. The old web page and daily digest are left out.
9. **One server** instead of three, so that each assistant needs one entry.
10. The computer app has **no own chat window**, and Android gets a **companion app** for reports.
11. Unsigned packages first. Paid signing for Windows and macOS is a later choice.

Left to the builder: function layout, the packaging tool and the technique for the app window, the title-similarity threshold, how the quality column is added to the existing database, and how a weekly brief is told apart from the daily digest in `delivery_log`.
