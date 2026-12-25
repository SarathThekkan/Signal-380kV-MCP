# 380kV Signal

Ask your own AI assistant about the Belgian electricity market. 380kV Signal is a local MCP server:
it finds the right public data, does the calculation, and gives every number a source and a date.
When the data is missing, it says so.

**Status: early version.** It works when installed from the source code, as below. There is no
installer yet. It has been used on Windows with Claude's desktop app; other systems and assistants
have not been tried.

This is an independent hobby project. It is not affiliated with, or endorsed by, Elia.

## What you can ask

- "What were the electricity imports from France in 2026, compared with 2025?"
- "Belgian nuclear plants were stopped this summer. What changed in the energy mix?"
- "Compare the gas price and the day-ahead electricity price over two years in one graph."
- "Make a performance report of Nemo Link for 2025 and 2026."

| Tool | What it does |
| --- | --- |
| `find_data` | Says which data exists for a quantity, place and period |
| `get_data` | Downloads the values with their unit, direction and gaps |
| `analyse` | Totals, shares, comparisons and events, calculated in tested code |
| `scenario` | What-if answers. They are not predictions |
| `plot` | Draws a chart |
| `make_brief`, `make_report` | Writes checked text; a report is an HTML file in `data/reports` |

No key for an AI model is needed: the model is the assistant you already use, with its own plan
and limits.

## Install

Needs Python 3.11 or later and Git.

```powershell
git clone https://github.com/SarathThekkan/Signal-380kV-MCP.git
cd Signal-380kV-MCP
py -m venv .venv
.venv\Scripts\python -m pip install -e .
```

On macOS and Linux use `python3 -m venv .venv` and `.venv/bin/python`.

Optional: day-ahead prices need a free ENTSO-E token. Copy `.env.example` to `.env` and fill it
in. Everything based on Elia data works without it.

## Connect to Claude's desktop app

Open Settings, then Developer, then Edit Config. If you cannot find it, the file is
`claude_desktop_config.json` in `%APPDATA%\Claude` (macOS: `~/Library/Application Support/Claude`).
Add this entry with the path of your own copy, save, and restart the app:

```json
{
  "mcpServers": {
    "signal380": {
      "command": "C:\\path\\to\\Signal-380kV-MCP\\.venv\\Scripts\\python.exe",
      "args": ["-m", "signal380", "mcp"]
    }
  }
}
```

Then ask: "Which data is there on electricity import from France in 2026?"

## Daily or weekly reports

The server has no scheduler of its own. An assistant that offers scheduled tasks can run a prompt
such as "Use signal380 to make a report of last week's imports and prices" every day or week, with
the computer on and the app open. This has not been tested yet, and may need a paid plan.

## Limits

- It covers the Belgian electricity system from public data. It does not forecast, and it does not
  prove what caused what.
- Public data can be late, incomplete or corrected later. Answers say so where the source does.
- A report with ENTSO-E values is not free to republish.
- The server runs on your computer, but your question and its answers go to the company behind
  your assistant. See [docs/security.md](docs/security.md).

## For developers

Also needs [gitleaks](https://github.com/gitleaks/gitleaks).

```powershell
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
git config core.hooksPath .githooks
python check.py
```

| Folder | Holds |
| --- | --- |
| `config/` | Source register, rules and thresholds, example profiles |
| `src/signal380/` | The code |
| `tests/` | Tests; `fixtures/` holds recorded real responses (ENTSO-E: made-up samples) |
| `docs/` | [Design](docs/design.md), sources, data dictionary, test plan and security |

## Data

Grid and balancing data: Elia Open Data, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
Monthly European gas price: World Bank
(its sources are Bloomberg and World Gas Intelligence). EU legislation: EUR-Lex. Energy news: European Commission, CC BY 4.0. Day-ahead prices: ENTSO-E,
only with your own token. All terms and credit lines are in [docs/sources.md](docs/sources.md).

## Licence

The code is under the [MIT licence](LICENSE). The data keeps the licence of its source.
