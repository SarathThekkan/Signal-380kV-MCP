-- Tables, explained in docs/data-dictionary.md. Times are UTC ISO 8601 text.
-- market_value: a revised value is a new row keyed by its fetch id, with the next `revision`;
-- the current value of a period is its highest revision (the latest fetch that changed it).
CREATE TABLE IF NOT EXISTS fetch_log (
    id TEXT PRIMARY KEY, source_id TEXT NOT NULL, fetched_at TEXT NOT NULL,
    status TEXT NOT NULL, file_path TEXT, fingerprint TEXT, error TEXT, seconds REAL);

-- document: one row per feed item, kept as first seen.
CREATE TABLE IF NOT EXISTS document (
    id TEXT PRIMARY KEY, source_id TEXT NOT NULL, url TEXT NOT NULL, title TEXT NOT NULL,
    doc_date TEXT NOT NULL, language TEXT NOT NULL, text TEXT NOT NULL,
    fetch_id TEXT NOT NULL REFERENCES fetch_log(id));

CREATE TABLE IF NOT EXISTS market_value (
    series TEXT NOT NULL, ts TEXT NOT NULL, resolution_min INTEGER NOT NULL, value REAL,
    unit TEXT NOT NULL, provisional INTEGER NOT NULL, is_simulated INTEGER NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0, fetch_id TEXT NOT NULL REFERENCES fetch_log(id),
    PRIMARY KEY (series, ts, fetch_id), UNIQUE (series, ts, revision));

-- market_event: one row per merged event; the id is stable for series, rule, start and rules
-- version, so a rerun updates the same row (for example a longer end).
CREATE TABLE IF NOT EXISTS market_event (
    id TEXT PRIMARY KEY, series TEXT NOT NULL, rule TEXT NOT NULL, start_ts TEXT NOT NULL,
    end_ts TEXT NOT NULL, peak_value REAL, reference_value REAL, deviation REAL,
    deviation_mad REAL, baseline_n INTEGER, rules_version TEXT NOT NULL, fetch_id TEXT);

-- user_setting: changes a reader made; the latest row per reader and setting counts.
CREATE TABLE IF NOT EXISTS user_setting (
    reader_id TEXT NOT NULL, setting TEXT NOT NULL, value TEXT NOT NULL, changed_at TEXT NOT NULL,
    changed_by TEXT NOT NULL);

-- dataset: the catalogue, one row per dataset; first and last are asked when a search needs them.
CREATE TABLE IF NOT EXISTS dataset (
    id TEXT PRIMARY KEY, source_id TEXT NOT NULL, body TEXT NOT NULL, refreshed_at TEXT NOT NULL,
    first TEXT, last TEXT, coverage_at TEXT);

-- gap: questions without suitable data; the words searched for, never the full question.
CREATE TABLE IF NOT EXISTS gap (
    id INTEGER PRIMARY KEY, asked_at TEXT NOT NULL, quantity TEXT NOT NULL, place TEXT NOT NULL,
    start TEXT NOT NULL, "end" TEXT NOT NULL, role TEXT NOT NULL, why TEXT NOT NULL);

-- data_row: downloaded rows of any dataset. filters also holds the period for day and month rows.
CREATE TABLE IF NOT EXISTS data_row (
    dataset_id TEXT NOT NULL, field TEXT NOT NULL, filters TEXT NOT NULL, step TEXT NOT NULL,
    ts TEXT NOT NULL, split TEXT NOT NULL, body TEXT NOT NULL, fetch_id TEXT NOT NULL,
    PRIMARY KEY (dataset_id, field, filters, step, ts, split));

-- chunk: one row per download, newest last; also the count behind the download limit.
CREATE TABLE IF NOT EXISTS chunk (
    dataset_id TEXT NOT NULL, field TEXT NOT NULL, filters TEXT NOT NULL, step TEXT NOT NULL,
    start TEXT NOT NULL, "end" TEXT NOT NULL, fetched_at TEXT NOT NULL);

-- selection: what a data_id stands for.
CREATE TABLE IF NOT EXISTS selection (data_id TEXT PRIMARY KEY, body TEXT NOT NULL);

-- result: one calculation; result_number: each of its numbers, found again by its ref.
CREATE TABLE IF NOT EXISTS result (
    id TEXT PRIMARY KEY, method TEXT NOT NULL, options TEXT NOT NULL, data_ids TEXT NOT NULL,
    notes TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS result_number (
    ref TEXT PRIMARY KEY, result_id TEXT NOT NULL, body TEXT NOT NULL);

-- chart: what a chart shows, kept so that a report can draw it again.
CREATE TABLE IF NOT EXISTS chart (id TEXT PRIMARY KEY, body TEXT NOT NULL);
