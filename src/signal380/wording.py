"""Words that state a cause, a future or a figure, wherever the assistant words something."""

import re

CAUSE = re.compile(
    r"\b(because|caus(e|es|ed|ing)|due to|led to|leads? to|result(s|ed|ing)? (in|from)|"
    r"as a result|thanks to|owing to|dr(iven|ives|ove) |trigger(s|ed|ing)?|"
    r"explain(s|ed|ing)?|forced|push(es|ed)? .*(up|down)|stem(s|med)? from|attributable|"
    r"in response to|which (cut|raised|lowered))",
    re.IGNORECASE,
)
PREDICTS = re.compile(
    r"\b(will|shall|going to|expected|forecasts?|tomorrow|upcoming|next (day|week|month|year))\b|"
    r"(?-i:\b(may|might|could)\b(?! 20\d\d))",
    re.IGNORECASE,
)
_UNIT = (
    r"(EUR/MWh|€/MWh|[kMGT]Wh|[kMGT]W|Wh|%|percent(age points?)?|euros?|EUR|€|\$|£|"
    r"billion|million|thousand|bn)"
)
WITH_UNIT = re.compile(rf"(\d[\d,.]*)\s*{_UNIT}(?![A-Za-z/])", re.IGNORECASE)
_COUNTS = (
    "one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|forty|fifty|"
    "sixty|seventy|eighty|ninety|hundred|thousand|million|billion|half|double|triple"
)
SPELLED = re.compile(
    rf"\b({_COUNTS})\b[\w -]{{0,12}}?\b([kMGT]Wh|[kMGT]W|percent|euros?|EUR)\b|"
    r"[€$£]\s*\d",
    re.IGNORECASE,
)
_NAMES = re.compile(r"\b20\d\d(-\d\d-\d\d)?\b|\b[A-Za-z]{3,}[ -]\d\b")  # years and plants
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def one_line(text: str) -> str:
    return " ".join(_CONTROL.sub(" ", text).split())


def states_something(text: str) -> bool:
    """Whether free text with no ref behind it gives a figure, a cause or a forecast."""
    rest = _NAMES.sub(" ", text)
    return any(
        found.search(rest) for found in (CAUSE, PREDICTS, WITH_UNIT, SPELLED, re.compile(r"\d"))
    )
