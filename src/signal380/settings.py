"""Per-user settings: ranges from rules.yaml; they filter stored events, never detection."""

import json
import math
import re
import sqlite3
from datetime import datetime
from typing import Any, Literal, cast

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from signal380 import sources
from signal380.rules import Event, config

USERS_DIR = sources.REGISTER.parent / "users"
SPECS: dict[str, dict[str, Any]] = config()["user_settings"]


def _allowed(spec: dict[str, Any]) -> str:
    kind = spec["type"]
    if kind in ("number", "integer"):
        noun = "a whole number" if kind == "integer" else "a number"
        return f"{noun} from {spec['min']} to {spec['max']}"
    if kind == "choice":
        return f"one of {', '.join(spec['choices'])}"
    return "a time as HH:MM" if kind == "time" else '"all" or a list of known series'


def _is_valid(spec: dict[str, Any], value: Any) -> bool:
    kind = spec["type"]
    if kind in ("number", "integer"):
        types = int if kind == "integer" else (int, float)
        if isinstance(value, bool) or not isinstance(value, types):
            return False
        return math.isfinite(value) and spec["min"] <= value <= spec["max"]
    if kind == "list":
        known = {s for source in sources.load_register().values() for s in source.series}
        return value == "all" or (isinstance(value, list) and all(v in known for v in value))
    if not isinstance(value, str):
        return False
    if kind == "time":
        return re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value) is not None
    return value in spec["choices"]


class UserSettings(BaseModel):
    """One reader's settings; anything not given takes the default from rules.yaml."""

    model_config = ConfigDict(extra="forbid", validate_default=False)
    floor: float = Field(default=SPECS["price_spike.floor"]["default"], alias="price_spike.floor")
    multiple: float = Field(
        default=SPECS["price_spike.multiple"]["default"], alias="price_spike.multiple"
    )
    spike_periods: int = Field(
        default=SPECS["price_spike.min_periods"]["default"], alias="price_spike.min_periods"
    )
    negative_periods: int = Field(
        default=SPECS["negative_price.min_periods"]["default"], alias="negative_price.min_periods"
    )
    series_watched: list[str] | Literal["all"] = SPECS["series_watched"]["default"]
    channel: str = SPECS["channel"]["default"]
    digest_time: str = SPECS["digest_time"]["default"]
    explanations: str = SPECS["explanations"]["default"]

    @field_validator("*", mode="before")
    @classmethod
    def _in_range(cls, value: Any, info: ValidationInfo) -> Any:
        name = str(info.field_name)
        key = cls.model_fields[name].alias or name
        if not _is_valid(SPECS[key], value):
            raise ValueError(f"{key} must be {_allowed(SPECS[key])}")
        return value

    def used(self) -> dict[str, Any]:
        """The settings in force, for answers and digests to state."""
        return self.model_dump(by_alias=True)


CHANGES = "SELECT setting, value FROM user_setting WHERE reader_id = ? ORDER BY changed_at, rowid"


def load_user(name: str, conn: sqlite3.Connection | None = None) -> UserSettings:
    """Settings from config/users/<name>.yaml; with `conn`, the reader's later changes win."""
    path = USERS_DIR / f"{name}.yaml"
    if not re.fullmatch(r"[a-z0-9_]+", name) or not path.is_file():
        raise ValueError(f"no such user: {name}")
    profile = cast(dict[str, Any], yaml.safe_load(path.read_text(encoding="utf-8")))
    values = dict(profile.get("settings") or {})
    if conn:
        values.update({k: json.loads(v) for k, v in conn.execute(CHANGES, (name,))})
    return UserSettings.model_validate(values)


def _periods(event: Event, resolution_min: int) -> int:
    span = datetime.fromisoformat(event.end_ts) - datetime.fromisoformat(event.start_ts)
    return round(span.total_seconds() / 60 / resolution_min) + 1


def apply_filter(
    events: list[Event],
    s: UserSettings | None,
    *,
    resolution_min: int = 15,
) -> list[Event]:
    """The events this reader sees. `s` None means "show everything". Only price_spike and
    negative_price have thresholds a reader can change."""
    if s is None:
        return events

    def shown(e: Event) -> bool:
        if s.series_watched != "all" and e.series and e.series not in s.series_watched:
            return False
        if e.rule == "negative_price":
            return _periods(e, resolution_min) >= s.negative_periods
        if e.rule != "price_spike":
            return True
        return (
            _periods(e, resolution_min) >= s.spike_periods
            and abs(e.deviation) > s.floor
            and (e.deviation_mad is None or abs(e.deviation_mad) > s.multiple)
        )

    return [e for e in events if shown(e)]
