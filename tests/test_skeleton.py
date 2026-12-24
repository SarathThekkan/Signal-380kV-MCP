"""The skeleton's own contract. These guard the config files every later task relies on."""

import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
import yaml

import signal380

ROOT = Path(__file__).resolve().parents[1]
SECRET_SUFFIXES = ("_KEY", "_TOKEN", "_PASSWORD", "_SECRET")


def load(rel: str) -> Any:
    return yaml.safe_load((ROOT / rel).read_text(encoding="utf-8"))


def test_package_has_version() -> None:
    assert signal380.__version__


def test_secrets_and_data_are_ignored() -> None:
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    for entry in (".env", "data/", "*.db", "private/"):
        assert entry in lines


def test_env_example_has_no_secret_values() -> None:
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        key, _, value = line.partition("=")
        if key.endswith(SECRET_SUFFIXES):
            assert value == "", f"{key} must be empty in .env.example"


def test_every_source_is_https_and_allowlisted() -> None:
    sources = load("config/sources.yaml")["sources"]
    ids = [s["id"] for s in sources]
    assert len(ids) == len(set(ids)), "source ids must be unique"
    for s in sources:
        url = urlparse(s["base_url"])
        assert url.scheme == "https", s["id"]
        assert url.hostname in s["allowed_hosts"], s["id"]
        assert s["terms_status"] in {"checked", "to_check"}, s["id"]
        assert isinstance(s["refresh_min"], int) and s["refresh_min"] > 0, s["id"]


def _in_range(spec: dict[str, Any], value: Any) -> bool:
    kind = spec["type"]
    if kind in {"number", "integer"}:
        if kind == "integer" and not isinstance(value, int):
            return False
        if isinstance(value, bool) or not isinstance(value, int | float):
            return False
        return spec.get("min", value) <= value <= spec.get("max", value)
    if kind == "choice":
        return value in spec["choices"]
    return True


@pytest.mark.parametrize("profile", sorted((ROOT / "config/users").glob("*.yaml")))
def test_user_profiles_use_allowed_settings(profile: Path) -> None:
    allowed = load("config/rules.yaml")["user_settings"]
    settings = yaml.safe_load(profile.read_text(encoding="utf-8"))["settings"]
    for key, value in settings.items():
        assert key in allowed, f"{profile.name}: {key} is not a user setting"
        assert _in_range(allowed[key], value), f"{profile.name}: {key}={value} out of range"


def test_numeric_defaults_are_in_range() -> None:
    for key, spec in load("config/rules.yaml")["user_settings"].items():
        if isinstance(spec["default"], int | float):
            assert _in_range(spec, spec["default"]), key


def test_every_rule_says_whether_the_explanation_engine_runs_for_it() -> None:
    """True for price_spike and negative_price only."""
    rules = load("config/rules.yaml")["rules"]
    explained = {name for name, r in rules.items() if r["explain"] is True}
    assert all(isinstance(r["explain"], bool) for r in rules.values())
    assert explained == {"price_spike", "negative_price"}


def test_every_dependency_is_pinned_to_one_version() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    needed = project["dependencies"] + project["optional-dependencies"]["dev"]
    assert [d for d in needed if "==" not in d] == []
