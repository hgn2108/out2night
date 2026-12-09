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


# --- NYC Open Data (Socrata) ---------------------------------------------------
# Two datasets are understood:
# - NYC Permitted Event Information (tvpp-9vvx), the default: event_name,
#   start_date_time, event_type, event_borough, event_location. No page link,
#   so the source link is the official record itself.
# - NYC Parks Events Listing (fudw-fgrp): title, date, start_time, HTML
#   description, cost_free, and url as a slug on nycgovparks.org.
# Each field tries the names both datasets use.
# Permits whose name shows they aren't something to go to: closures, upkeep,
# displays and installations left up for days.
NOT_AN_EVENT = re.compile(r"\bclosures?\b|\bclosed\b|maintenance|\brepairs?\b|menorah|creche|"
                          r"\bdisplay\b|installation|\bstorage\b|\bstaging\b|set[- ]?up|\btesting\b",
                          re.I)
EARLY_HOUR = 6            # a permit starting before 6am...
LONG_HOURS = 6            # ...and lasting this long (or open-ended) is a permit window, not a showtime

# Permitted-event types that aren't something to go to (games, film shoots, setup).
NOT_PUBLIC = re.compile(r"sport|production|construction|rigging|load in|filming|"
                        r"block party|religious|demonstration|press|theater load", re.I)


# Permitted-event types held on public streets and plazas, open to anyone walking by.
OPEN_TO_ALL = re.compile(r"street event|street fair|farmers market|plaza|parade", re.I)


def _first(raw: dict, *keys: str) -> str:
    for k in keys:
        v = raw.get(k)
        if v not in (None, ""):
            return v if isinstance(v, str) else str(v)
    return ""


def _strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&#39;", "'")
    return re.sub(r"\s+", " ", text).strip()


def from_open_data(raw: dict) -> Event | None:
    title = _first(raw, "event_name", "title", "name")
    start = _parse_dt(_first(raw, "start_date_time", "date", "startdate", "start_date"),
                      _first(raw, "start_time", "starttime") or None)
    if not title or not start:
        return None
    event_type = _first(raw, "event_type", "category", "categories")
    if NOT_PUBLIC.search(event_type) or NOT_AN_EVENT.search(title):
        return None
    if _all_day_permit(raw, start):
        return None

    description = _strip_html(_first(raw, "description", "snippet"))
    cost_text = _first(raw, "cost_description", "cost")
    free_flag = _first(raw, "cost_free", "free").lower()
    if free_flag in ("1", "true", "yes", "y"):
        price, cost_text = 0.0, cost_text or "free"
    elif free_flag == "" and "event_type" in raw:
        price, cost_text = 0.0, "free (public permitted event)"
    else:
        price = None
    age_rule, quote = age_from_text(description, cost_text)
    if age_rule == "not_stated" and OPEN_TO_ALL.search(event_type):
        # A permit for a public street, plaza, market or parade: nobody can be turned away.
        age_rule, quote = "all_ages", f"Public {event_type.lower()} on a city-permitted street or plaza"

    borough = _first(raw, "event_borough", "borough", "boro")
    borough = BOROUGH_CODES.get(borough.upper(), borough.title()) if borough else ""
    raw_id = _first(raw, "event_id", "id", "eventid")
    return Event(
        id=f"nyc-{raw_id or _hash_id(title, str(start))}",
        title=title.title() if title.isupper() else title,
        start=start,
        date_text_raw=f"{start:%a %b %d, %-I:%M%p}",
        venue=_first(raw, "event_location", "location_description", "location"),
        neighborhood="",
        borough=borough,
        price_min=price,
        price_max=price,
        price_note=cost_text,
        age_rule=age_rule,
        age_evidence_quote=quote,
        category=event_type.split(",")[0].strip().lower(),
        vibe_tags=["free"] if price == 0 else [],
        source_type="search",
        source_name="nyc_open_data",
        source_url=_open_data_url(raw, start, raw_id),
        evidence_quote=title,
        confidence=0.9,
    )

def _all_day_permit(raw: dict, start: datetime) -> bool:
    """A permit that starts in the small hours and runs most of the day has no real showtime."""
    if start.hour >= EARLY_HOUR or "event_type" not in raw:
        return False
    end = _parse_dt(_first(raw, "end_date_time", "enddate", "end_date") or None)
    return end is None or (end - start).total_seconds() >= LONG_HOURS * 3600


def _open_data_url(raw: dict, start: datetime, raw_id: str) -> str:
    url = raw.get("url")
    if isinstance(url, dict):
        url = url.get("url", "")
    if url and url.startswith("http"):
        return url
    if url:                                     # Parks listing: a slug
        return f"https://www.nycgovparks.org/events/{start:%Y/%m/%d}/{url}"
    dataset = raw.get("_dataset", "tvpp-9vvx")
    if raw_id:                                  # the official permit record
        return f"https://data.cityofnewyork.us/resource/{dataset}.json?event_id={raw_id}"
    return ""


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