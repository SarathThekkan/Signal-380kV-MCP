# Design: gas price (M5), approved 25 December 2026

## Intent

A reader asks: "Find the relation between gas price and electricity price, and plot both in one
graph for the last two years." Today the answer is "no suitable data".

## Approaches

| Approach | For | Against |
| --- | --- | --- |
| **World Bank monthly, "Natural gas, Europe" (chosen)** | Free, no key, two years and more | Monthly only, US dollars |
| The reader's own daily file | Daily detail | The reader must fetch and license it |
| ACER daily LNG price (in design.md until now) | Daily | An LNG price, not the pipeline hub price; terms not checked |
| Energinet daily gas price | Free API | Excluded from Energinet's open licence |

The owner chose the World Bank series on 25 December 2026.

## Source and terms

- File: "Monthly prices" (XLSX) linked from worldbank.org/en/research/commodity-markets.
- Series: "Natural gas, Europe", the Dutch TTF price, US dollars per million Btu.
- World Bank datasets are CC BY 4.0 unless labelled otherwise. Some contain third-party data with
  its own terms, shown in the file's "Description" sheet. **Read that sheet first; if this series is
  restricted, stop and ask.**
- Each installation downloads its own copy. No value is committed to this repository.
- Credit: "World Bank, Commodity Price Data (The Pink Sheet)".

## What is built

1. **Gas price source.** One row in `config/sources.yaml`; download through `sources.fetch`, at
   most once a day; read the one column with the standard library (no new dependency). Found by
   `find_data` for "gas price", read by `get_data` with monthly rows.
2. **Day-ahead history.** `get_data` downloads the days it does not have from ENTSO-E (needs the
   reader's token). Today only days collected by hand are stored.
3. **One graph.** `plot` shows series with different units as an index (first common month = 100),
   and the table keeps the original values and units.
4. **The relation.** `analyse` compares the two monthly series. The answer says how closely they
   moved together, over how many months, and that this does not show cause.

## Not in this design

Daily or forecast gas prices, currency conversion, and gas in `scenario`.

## Limits the answer must state

- About 23 monthly points, a small sample.
- The latest gas month can be one month behind.
- Without an ENTSO-E token there is no day-ahead price; the imbalance price is offered instead and
  named as such.

## Done when

The question above returns one graph with both series, the comparison, both sources and the limits.
Tests use a made-up sample file, never the internet.
