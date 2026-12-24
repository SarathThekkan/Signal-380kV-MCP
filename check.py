"""The one gate: `python check.py` before every commit, `python check.py --push` before a push.

Runs lint, format, types, tests, security scans. Every step runs, then a summary is printed,
and the exit code is 1 if any step failed or a tool is missing.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = sys.executable
STRICT_FILES = {"rules.py", "settings.py", "checker.py"}
STRICT_FLOOR, DEFAULT_FLOOR = 90.0, 75.0
COVERAGE_JSON = ROOT / "coverage.json"


def _available(cmd: list[str]) -> bool:
    if cmd[0] == PY:
        return importlib.util.find_spec(cmd[2]) is not None
    return shutil.which(cmd[0]) is not None


def run(name: str, cmd: list[str]) -> bool:
    print(f"--> {name}", flush=True)
    if not _available(cmd):
        print(f"    MISSING: {cmd[2] if cmd[0] == PY else cmd[0]} (see README, Set up)")
        return False
    return subprocess.run(cmd, cwd=ROOT, check=False).returncode == 0


def coverage_floors() -> bool:
    print("--> coverage floors", flush=True)
    if not COVERAGE_JSON.exists():
        print("    no coverage.json")
        return False
    files = json.loads(COVERAGE_JSON.read_text(encoding="utf-8"))["files"]
    ok = True
    for path, data in files.items():
        floor = STRICT_FLOOR if Path(path).name in STRICT_FILES else DEFAULT_FLOOR
        pct = float(data["summary"]["percent_covered"])
        if pct < floor:
            print(f"    {path}: {pct:.0f}% < {floor:.0f}%")
            ok = False
    return ok


def steps(push: bool) -> list[tuple[str, list[str]]]:
    pytest = [PY, "-m", "pytest"]
    if push:
        pytest += ["--cov=signal380", "--cov-report=json:coverage.json"]
    in_git = (ROOT / ".git").exists()
    # "protect --staged" and "detect" work in every gitleaks 8 version.
    leaks = ["gitleaks", "detect", "--redact", "--no-banner"]
    if not push:
        leaks = ["gitleaks", "protect", "--staged", "--redact", "--no-banner"]
    result = [
        ("ruff lint", [PY, "-m", "ruff", "check", "."]),
        ("ruff format", [PY, "-m", "ruff", "format", "--check", "."]),
        ("mypy", [PY, "-m", "mypy"]),
        ("pytest", pytest),
        ("bandit", [PY, "-m", "bandit", "-c", "pyproject.toml", "-r", "src", "-q"]),
    ]
    if in_git:
        result.append(("gitleaks", leaks))
    else:
        print("note: not a git repository yet, gitleaks skipped")
    if push:
        result.append(("pip-audit", [PY, "-m", "pip_audit"]))
    return result


def main() -> int:
    push = "--push" in sys.argv[1:]
    results = [(name, run(name, cmd)) for name, cmd in steps(push)]
    if push:
        results.append(("coverage floors", coverage_floors()))
    print("\nSummary")
    for name, ok in results:
        print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    return 0 if all(ok for _, ok in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
