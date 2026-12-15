"""Normalization used for matching only. Raw values are what gets shown and written."""
from __future__ import annotations

import re

_STREET_WORDS = {
    "boulevard": "blvd", "street": "st", "road": "rd", "avenue": "ave", "drive": "dr", "lane": "ln",
    "pk": "pike", "north": "n", "south": "s", "east": "e", "west": "w",
    "northwest": "nw", "northeast": "ne", "southwest": "sw", "southeast": "se",
}

# website care offering -> CRM care_type
CARE_TYPES = {
    "Assisted Living": "Assisted Living",
    "Memory Support": "Memory Care",
    "Short-Term Rehabilitation & Nursing": "Skilled Nursing",
}


def _words(value: str | None) -> list[str]:
    return re.findall(r"[a-z0-9]+", (value or "").lower().replace("&", " and "))


def street(value: str | None) -> str:
    return " ".join(_STREET_WORDS.get(w, w) for w in _words(value))


def city(value: str | None) -> str:
    return " ".join(_words(value))


def state(value: str | None) -> str:
    return (value or "").strip().upper()


def zip5(value: str | None) -> str:
    return (value or "").strip()[:5]


def name(value: str | None) -> str:
    """Ignores case, punctuation, '&'/'and' and the word 'the'. 'of' vs 'at' still differs."""
    return " ".join(w for w in _words(value) if w != "the")


def phone(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def care_types(offerings: list[str]) -> list[str]:
    return [CARE_TYPES[o] for o in offerings if o in CARE_TYPES]
