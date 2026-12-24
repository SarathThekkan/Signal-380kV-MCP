# Security and privacy

What is stored, what leaves the computer, what could go wrong and what stops it. "Now" means the
code does it today. Otherwise the task that builds it is named.

## In short

- The tool runs on the user's own computer. There is no server of ours, no account and no tracking.
- It reads public data only. It cannot trade, send email or change anything at a source.
- **The user's question and the tool's answers go to the company behind their assistant** (Anthropic, OpenAI or Google), under that company's terms.
- The only secret is the optional ENTSO-E token.

## What goes where

| Data | Stored on the computer | Goes to the data source | Goes to the AI provider |
| --- | --- | --- | --- |
| The question, as typed | Not by the tool; the assistant app may keep it | No | **Yes** |
| Search words, place, period | Only if nothing was found (`gap` table) | Only as a data request | Yes |
| Public data and results | Yes, `data/` | No | The part shown: previews, results, briefs |
| ENTSO-E token | `.env` now; the computer's password store from M9 | Only to ENTSO-E, over https | **Never** |
| Role and settings | Yes | No | Yes, when a tool returns them |
| Name, email address | Not asked for | No | Only if the user types it in the chat |
| IP address | No | Yes, as with any website | Yes, as with any app |

Downloaded replies stay in `data/raw/` until the user deletes them. Nothing removes them
automatically yet. Deleting the `data/` folder removes everything the tool has stored.

## What could go wrong

| # | Risk | What stops it | State |
| --- | --- | --- | --- |
| 1 | A text in a dataset or news item gives orders to the assistant ("ignore your rules") | Source text is returned only in marked fields. No tool can send, pay or delete, so an order has little to work with. Markup is removed from feed texts | Markup: now. Marked fields: M1 |
| 2 | The assistant is led to fetch from a dangerous address | No tool takes a web address. Only https and listed hosts, also after a redirect | Now; checked paths: M1 |
| 3 | A search value changes the request or the database query | All SQL uses bound values. Field names and filters must exist in the catalogue; values are escaped | SQL: now. Filters: M2 |
| 4 | The token leaks | Removed from addresses, saved replies and errors; `.env` is never committed; secret scan before every commit | Now |
| 5 | A very large or broken reply fills memory or disk | Size and time limit per download, at most 3 redirects, XML with a DTD refused; 200,000 rows and 20 downloads in 10 minutes | First part: now. Rows and downloads: M2 |
| 6 | A report runs code when opened | All text is escaped, no scripts and no outside files; the tool chooses the folder and the file name | M4 |
| 7 | A wrong number looks certain | Each number comes from a stored result; checks drop what does not match; doubtful data is marked | Checker: now. Calculated numbers: M4 |
| 8 | A harmful or faulty library | Fixed versions, known-weakness check before each push, few libraries. The name is checked on PyPI first | Now |
| 9 | Someone changes the download file | Published only on GitHub Releases, with a checksum (SHA-256). Packages are not signed at first, so Windows and macOS show a warning. The guide explains this | M10, M13 |
| 10 | Another program on the computer reads the data | Not stopped: the database is not encrypted. It holds public data only | Accepted |
| 11 | Private data reaches the public repository | `private/`, `data/` and `.env` are ignored; files are added by name; a check of the full history before the first push | Now |

## What we cannot prevent

- The assistant can still add its own text around a brief, or misunderstand a question. The test plan measures this.
- What the AI provider keeps and for how long. The user chooses the provider and its settings.
- Advice for users: do not type trade positions, customer names or other company secrets in the question. If your company has rules for AI tools, follow them.

## Rules for every new tool

1. It takes no web address, no file path and no program code.
2. It checks every input before anything leaves the computer.
3. It returns limited output, with source text in marked fields.
4. It writes nothing outside the tool's own folder.
5. Its tests include one harmful input.

## Reporting a problem

GitHub's private reporting ("Report a vulnerability") is switched on when the repository is
created. The README then links to it. No email address is published.
