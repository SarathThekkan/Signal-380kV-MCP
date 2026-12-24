"""How to read the data: everyday words for datasets and places, from config/terms.yaml."""

import re
import unicodedata
from pathlib import Path

import yaml
from pydantic import BaseModel

from signal380 import sources

TERMS = sources.REGISTER.with_name("terms.yaml")


def _split(text: str) -> list[str]:
    """The words of a text in small letters without accents."""
    letters = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(c for c in letters if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9]+", plain)


class Term(BaseModel):
    words: list[str]
    means: str
    dataset: str
    field: str | None = None


class Place(BaseModel):
    words: list[str]
    field_values: dict[str, str]  # the value to filter on, per field; empty: all of Belgium
    capacity_mw: float | None = None
    source_url: str | None = None


class Terms(BaseModel):
    ignore: list[str]
    monthly: list[str]
    plans: list[str]
    terms: list[Term]
    places: list[Place]

    def words(self, text: str) -> frozenset[str]:
        """The words that count: without accents, plural -s and the words to ignore."""
        return frozenset(
            w[:-1] if len(w) > 3 and w.endswith("s") else w
            for w in _split(text)
            if w not in self.ignore
        )

    def matching(self, quantity: str) -> list[Term]:
        asked = self.words(quantity)
        return [t for t in self.terms if any(self.words(w) == asked for w in t.words)]

    def place(self, name: str) -> Place | None:
        asked = _split(name)  # nothing is ignored in a name: Belgium is a place too
        return next((p for p in self.places if any(_split(w) == asked for w in p.words)), None)


def load_terms(path: Path = TERMS) -> Terms:
    return Terms.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
