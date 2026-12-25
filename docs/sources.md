# Sources and licences

Every source the tool uses, what its terms allow, and what may be in this public repository.
Terms read on 24 December 2026. This is our reading of the terms, not legal advice.

The MIT licence covers the code only. The data keeps the licence of its source.

## Overview

| Source | Key | Licence | Read by the tool | Recorded replies in this repository |
| --- | --- | --- | --- | --- |
| Elia Open Data | None | CC BY 4.0 | Yes | **Yes**, with credit |
| ENTSO-E: day-ahead price, actual load | Free token | Terms of Use; **not** on the free re-use list | Yes, each user with their own token | **No**: made-up samples only |
| ENTSO-E: outages of power plants | Same token | Same; **not** on the list | Yes, parser only (checked 25 December 2026) | **No** |
| EUR-Lex feed | None | Re-use allowed; metadata CC0 | Yes | **Yes**, with credit |
| European Commission energy news feed | None | CC BY 4.0 unless marked otherwise | Yes | **Yes**, text only, no images |
| BCG and PwC reports (data centres) | None | Copyright of the publisher | A person types in single figures | Figure, title, date and link only; never the file |
| World Bank: monthly European gas price | None | CC BY 4.0 by default | Yes, each installation downloads its own | **No**: made-up samples only |
| ACER: LNG price and news | None | **Not cleared** | **No**, blocked | No |

`config/sources.yaml` holds the same sources for the code. The code refuses a source whose
`terms_status` is not `checked`.

## Elia Open Data

| | |
| --- | --- |
| Address | `https://opendata.elia.be/api/explore/v2.1/catalog/datasets` |
| Terms | [Elia Open Data Licence](https://opendata.elia.be/pages/licence) (CC BY 4.0). All ten datasets checked on 24 December name this licence |
| Credit line | Source: Elia Open Data, dataset `<id>`, CC BY 4.0. Totals and percentages calculated by 380kV Signal. |
| Access | Documented API only, no reading of web pages |
| Our limits | 20 downloads in 10 minutes; 60 seconds and 60 MB per download |

- CC BY asks us to say that we changed the data. The second sentence of the credit line does this.
- Balancing data can be revised. Its status (`NotValidated`, `DataIssue`, `Validated`) is always kept.
- **Speed, measured on 24 December:** one monthly total took 1.4 to 7 seconds. With six requests at the same time, each took 25 to 33 seconds. So requests are sent one after another.

## ENTSO-E Transparency Platform

| | |
| --- | --- |
| Address | `https://web-api.tp.entsoe.eu/api` |
| Terms | [Terms of Use](https://transparencyplatform.zendesk.com/hc/en-us/articles/40921911218961), in force since 1 November 2023, and the [list of data for free re-use](https://transparencyplatform.zendesk.com/hc/article_attachments/40921869379729) of 18 October 2023 |
| Credit line | Source: ENTSO-E Transparency Platform. |
| Access | Documented API, with the user's own token |

What the official documents say:

- Data on the list is CC BY 4.0. For other data, a user who risks harming the owner's copyright must first ask the owner (clause 3.1).
- **Day-ahead prices (12.1.d) and actual total load (6.1.a) are not on the list.** Outages of power plants are not on it either.
- Nemo Link data from ENTSO-E is excluded from the free licence. We take Nemo Link flows from Elia, so this does not affect us.
- The name ENTSO-E may be used only to name the source, never to suggest support. The list must be checked again before each re-use.

What follows for this project:

1. No recorded ENTSO-E reply in this repository or its history. Tests use made-up samples with the same structure.
2. The tool never comes with ENTSO-E data. Each user requests a token and accepts the terms.
3. Documents, screenshots, the video and posts show no ENTSO-E values.
4. A report that contains ENTSO-E values says: "Contains ENTSO-E data that is not free to republish. Ask the owner before you share this."

## World Bank, Commodity Price Data

| | |
| --- | --- |
| Address | The link "Monthly prices" on `https://www.worldbank.org/en/research/commodity-markets` |
| Terms | [Dataset terms](https://datacatalog.worldbank.org/public-licenses): CC BY 4.0 unless labelled otherwise |
| Credit line | World Bank, Commodity Price Data (The Pink Sheet). |
| Our limits | Once a day |

- Read on 25 December 2026: the file states no restriction for "Natural gas, Europe". Its sources are
  **Bloomberg, World Gas Intelligence** and the World Bank. The World Bank's terms say third-party
  data can have its own conditions, so check again before republishing values.
- The address of the file changes about once a year. When it does, `get_data` says the source did
  not answer or serves an old month; put the new link in `config/sources.yaml`.
- One value per month, in US dollars per million Btu (Dutch TTF).

## EUR-Lex

- Address: `https://eur-lex.europa.eu/EN/display-feed.rss`, feed 162 (Parliament and Council legislation).
- Terms: [legal notice](https://eur-lex.europa.eu/content/legal-notice/legal-notice.html). Legal documents may be re-used, also commercially, unless marked otherwise. Metadata is CC0. The EUR-Lex logo needs permission, so we do not use it.
- Credit line: Source: EUR-Lex, © European Union.

## European Commission energy news

- Address: `https://energy.ec.europa.eu/node/2/rss_en`.
- Terms: [legal notice](https://commission.europa.eu/legal-notice_en). Content owned by the EU is CC BY 4.0 unless marked otherwise. Logos and work by others are excluded.
- Credit line: Source: European Commission, © European Union, CC BY 4.0.

## Not used, and why

| Source | Reason |
| --- | --- |
| ACER | Terms not cleared. The owner checks them before M5 |
| CREG, elia.be | No feed found for CREG; elia.be refuses automated requests. We do not work around a refusal |
| EDF, Engie | Not a source of the tool |
| TTF gas and carbon prices | No free source with clear re-use terms found |

## Adding a source

1. Read the terms. Note address, licence, credit line and limits in this file.
2. Decide if recorded replies may be public. If this is not clear, the answer is no.
3. Add a row to `config/sources.yaml`. The owner sets `terms_status: checked`.
