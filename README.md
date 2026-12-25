# 380kV Signal

Ask your own AI assistant about the Belgian electricity market. 380kV Signal finds the right public
data, does the calculation, and gives every number a source and a date. When the data is missing,
it says so.

**Status: in development. There is nothing to install yet.** The code so far collects and checks
the data; the tools for Claude and other assistants are being built. See the
[design](docs/design.md) and the [build plan](docs/build-plan-1.md).

This is an independent project. It is not affiliated with, or endorsed by, Elia.

The tool runs on your own computer, but your question and its answers go to the company behind your
assistant. See [docs/security.md](docs/security.md).

## For developers

Needs Python 3.11 or later and [gitleaks](https://github.com/gitleaks/gitleaks).

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
git config core.hooksPath .githooks
python check.py
```

An ENTSO-E token is optional. To use one, copy `.env.example` to `.env` and fill it in.

| Folder | Holds |
| --- | --- |
| `config/` | Source register, rules and thresholds, example profiles |
| `src/signal380/` | The code |
| `tests/` | Tests; `fixtures/` holds recorded real responses (ENTSO-E: made-up samples) |
| `docs/` | Design, build plan, sources, data dictionary, test plan and security |

## Connect to Claude Desktop

In Claude Desktop open Settings, then Developer, then Edit Config. Add this entry, with the path of
your own copy, save, and restart Claude Desktop:

```json
{
  "mcpServers": {
    "signal380": {
      "command": "C:\\path\\to\\Signal380\\.venv\\Scripts\\python.exe",
      "args": ["-m", "signal380", "mcp"]
    }
  }
}
```

Then ask: "Which data is there on electricity import from France in 2026?"
On macOS and Linux the command is `.venv/bin/python`. The tools: `find_data` says which data exists, `analyse` calculates, `scenario` answers what-if questions, `plot` draws a chart, `make_brief` and `make_report` write checked text (reports go to a `reports` folder next to the database), and `get_data` downloads the values
with their unit, direction and gaps. Then ask: "What were the imports from France in July 2026?"

## Data

Grid and balancing data: Elia Open Data, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
EU legislation: EUR-Lex. Energy news: European Commission, CC BY 4.0. Day-ahead prices: ENTSO-E,
only with your own token. All terms and credit lines are in [docs/sources.md](docs/sources.md).

## Licence

The code is under the [MIT licence](LICENSE). The data keeps the licence of its source.
