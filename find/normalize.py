"""Normalizer: maps each source's raw records into the shared Event schema. Owner: Person A.

Rules that hold for every source:
- The id is "<source>-<source's own id>", or a hash when the source has none.
- age_rule is set only from words in the source ("21+", "18 and over",
  "all ages"). If the source says nothing, it is "not_stated". Never guessed.
- age_evidence_quote keeps the exact words the age rule came from.
- A record with no title or no usable date is dropped (returns None).
"""

import hashlib
import re
from datetime import datetime

from schemas import Event

_AGE_PATTERNS = [
    ("21_plus", re.compile(r"[^.;\n]*\b(21\s*\+|21 and (?:over|up|older)|over 21|21 or older)[^.;\n]*", re.I)),
    ("18_plus", re.compile(r"[^.;\n]*\b(18\s*\+|18 and (?:over|up|older)|over 18|18 or older)[^.;\n]*", re.I)),
    ("all_ages", re.compile(r"[^.;\n]*\b(all ages|all-ages|family[- ]friendly|kids welcome)[^.;\n]*", re.I)),
]

# Ticketmaster and other sources name the city, not the borough.
CITY_TO_BOROUGH = {
    "new york": "Manhattan", "manhattan": "Manhattan", "brooklyn": "Brooklyn",
    "queens": "Queens", "bronx": "Bronx", "the bronx": "Bronx", "staten island": "Staten Island",
    "long island city": "Queens", "astoria": "Queens", "flushing": "Queens",
    "jamaica": "Queens", "forest hills": "Queens", "ridgewood": "Queens",
}
BOROUGH_CODES = {"M": "Manhattan", "B": "Brooklyn", "Q": "Queens", "X": "Bronx", "R": "Staten Island"}


def age_from_text(*texts: str) -> tuple[str, str]:
    """Return (age_rule, evidence quote) read from free text, strictest rule first."""
    text = " \n".join(t for t in texts if t)
    for rule, pattern in _AGE_PATTERNS:
        if m := pattern.search(text):
            return rule, m.group(0).strip()[:200]
    return "not_stated", ""


def _hash_id(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:10]


def _parse_dt(day: str | None, clock: str | None = None) -> datetime | None:
    if not day:
        return None
    try:
        if clock:                          # a separate time wins over a midnight date stamp
            clock = clock if clock.count(":") == 2 else f"{clock}:00"
            value = f"{day[:10]}T{clock[:8]}"
        else:
            value = day if "T" in day else f"{day[:10]}T00:00:00"
        return datetime.fromisoformat(value.replace("Z", "")).replace(tzinfo=None)
    except ValueError:
        return None


def _money(value) -> float | None:
    try:
        return round(float(value), 2) if value is not None and value != "" else None
    except (TypeError, ValueError):
        return None


def borough_from(city: str) -> str:
    return CITY_TO_BOROUGH.get((city or "").strip().lower(), "")


# --- Ticketmaster Discovery API: one item of _embedded.events ---------------

def from_ticketmaster(raw: dict) -> Event | None:
    title = raw.get("name")
    start = _parse_dt(raw.get("dates", {}).get("start", {}).get("localDate"),
                      raw.get("dates", {}).get("start", {}).get("localTime"))
    if not title or not start:
        return None

    venue = (raw.get("_embedded", {}).get("venues") or [{}])[0]
    city = venue.get("city", {}).get("name", "")
    prices = raw.get("priceRanges") or []
    notes = " ".join(filter(None, [raw.get("pleaseNote"), raw.get("info")]))

    age_rule, quote = age_from_text(notes)
    if age_rule == "not_stated" and raw.get("ageRestrictions", {}).get("legalAgeEnforced"):
        age_rule, quote = "21_plus", "Ticketmaster: legal drinking age enforced"

    cls = (raw.get("classifications") or [{}])[0]
    segment = cls.get("segment", {}).get("name", "")
    genre = cls.get("genre", {}).get("name", "")
    return Event(
        id=f"tm-{raw.get('id') or _hash_id(title, str(start))}",
        title=title,
        start=start,
        date_text_raw=f"{start:%a %b %d, %-I:%M%p}",
        venue=venue.get("name", ""),
        address=(venue.get("address") or {}).get("line1", ""),
        neighborhood="",
        borough=borough_from(city),
        price_min=_money(min((p.get("min") for p in prices if p.get("min") is not None), default=None)),
        price_max=_money(max((p.get("max") for p in prices if p.get("max") is not None), default=None)),
        price_note="" if prices else "price not listed on Ticketmaster",
        age_rule=age_rule,
        age_evidence_quote=quote,
        category=_category(segment, genre),
        vibe_tags=[t.lower() for t in (genre, cls.get("subGenre", {}).get("name", ""))
                   if t and t.lower() not in ("undefined", "other")][:4],
        source_type="search",
        source_name="ticketmaster",
        source_url=raw.get("url", ""),
        evidence_quote=title,
        confidence=0.95,
    )


def _category(segment: str, genre: str) -> str:
    g, s = genre.lower(), segment.lower()
    if "comedy" in g or "comedy" in s:
        return "comedy"
    if s == "music":
        return "music"
    if "film" in s or "film" in g:
        return "film"
    if s == "arts & theatre":
        return "theatre"
    if s == "sports":
        return "sports"
    return g or s


# --- NYC Open Data (Socrata), NYC Parks events --------------------------------
# Column names vary between Parks datasets, so each field tries several names.

def _first(raw: dict, *keys: str) -> str:
    for k in keys:
        v = raw.get(k)
        if v not in (None, ""):
            return v if isinstance(v, str) else str(v)
    return ""


def from_open_data(raw: dict) -> Event | None:
    title = _first(raw, "title", "name", "event_name")
    start = _parse_dt(_first(raw, "startdate", "start_date", "date", "start_date_time"),
                      _first(raw, "starttime", "start_time") or None)
    if not title or not start:
        return None

    description = _first(raw, "description", "snippet")
    cost_text = _first(raw, "cost_description", "cost")
    free = _first(raw, "cost_free", "free").lower() in ("1", "true", "yes", "y")
    price = 0.0 if free else None
    age_rule, quote = age_from_text(description, cost_text)

    borough = _first(raw, "borough", "boro")
    borough = BOROUGH_CODES.get(borough.upper(), borough.title()) if borough else ""
    url = _first(raw, "url", "link", "event_url")
    if isinstance(raw.get("url"), dict):
        url = raw["url"].get("url", "")
    raw_id = _first(raw, "event_id", "id", "eventid")
    return Event(
        id=f"nyc-{raw_id or _hash_id(title, str(start))}",
        title=title,
        start=start,
        date_text_raw=f"{start:%a %b %d, %-I:%M%p}",
        venue=_first(raw, "location_description", "location", "park_name", "parknames"),
        neighborhood="",
        borough=borough,
        price_min=price,
        price_max=price,
        price_note=cost_text,
        age_rule=age_rule,
        age_evidence_quote=quote,
        category=_first(raw, "category", "categories", "event_type").split(",")[0].strip().lower(),
        vibe_tags=["free"] if free else [],
        source_type="search",
        source_name="nyc_open_data",
        source_url=url,
        evidence_quote=title,
        confidence=0.9,
    )


# --- Gemini with Google Search grounding: one JSON object we asked for -------

def from_grounding(raw: dict) -> Event | None:
    title = raw.get("title")
    start = _parse_dt(raw.get("start"))
    if not title or not start:
        return None
    age_rule = raw.get("age_rule") if raw.get("age_rule") in (
        "all_ages", "18_plus", "21_plus") else "not_stated"
    quote = raw.get("age_evidence_quote") or ""
    if age_rule != "not_stated" and not quote:
        age_rule = "not_stated"            # a rule without the words behind it is a guess
    return Event(
        id=f"web-{_hash_id(title, str(start), raw.get('venue') or '')}",
        title=title,
        start=start,
        date_text_raw=raw.get("date_text") or f"{start:%a %b %d, %-I:%M%p}",
        venue=raw.get("venue") or "",
        neighborhood=raw.get("neighborhood") or "",
        borough=raw.get("borough") or "",
        price_min=_money(raw.get("price_min")),
        price_max=_money(raw.get("price_max")),
        price_note=raw.get("price_note") or "",
        age_rule=age_rule,
        age_evidence_quote=quote,
        category=(raw.get("category") or "").lower(),
        source_type="search",
        source_name="web_search",
        source_url=raw.get("url") or "",
        evidence_quote=raw.get("evidence") or title,
        confidence=0.6,                    # found by the model; Person B's verify() checks it
    )