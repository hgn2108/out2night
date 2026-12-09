"""Checks run on every extracted event before it reaches the stash. Owner: Person B.

The extractor only reads what the flyer says. These checks catch what a flyer
gets wrong or leaves out: a weekday that doesn't match the date, an event in
another city, or a venue with no address. Each finding is written to
event.intake_notes, and anything doubtful lowers confidence so the user is
asked to confirm before saving.
"""

import os
import re
from datetime import date

import requests

from schemas import Event
from tracing import observe

MAX_READ = 8     # events read from one post
DOUBTFUL = 0.5   # below CONFIRM_BELOW in stash/api.py, so the user confirms first

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_WEEKDAY = re.compile(r"\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*\b", re.I)

NYC_PLACES = {"new york", "new york city", "nyc", "ny", "manhattan", "brooklyn", "queens",
              "bronx", "the bronx", "staten island", "long island city", "astoria", "harlem",
              "williamsburg", "bushwick", "flushing", "jackson heights"}
BOROUGHS = {"Manhattan", "Brooklyn", "Queens", "Bronx", "The Bronx", "Staten Island"}

PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
NYC_CENTER = {"latitude": 40.7128, "longitude": -74.0060}


@observe(name="intake_checks")
def run(event: Event, today: date) -> Event:
    _check_weekday(event, today)
    _lookup_venue(event)
    _check_city(event)
    return event


def roundup(event: Event, roundup_by: str, index: int, events: int, listed: int,
            cut_off: bool, date_from_header: bool) -> None:
    """Guards for posts that list many events, such as "things to do this weekend".

    Roundup items carry less detail than an organizer's own flyer, borrow their
    date from the post's heading, and are often cut off at the screen's edge.
    """
    if roundup_by:
        where = f", one of {listed} items" if listed > 1 else ""
        event.intake_notes.append(f"From a roundup by {roundup_by}{where}, not the organizer. "
                                  "Check the listing before you go.")
        if not event.source_name:
            event.source_name = roundup_by
    if index == 0 and events > MAX_READ:
        event.intake_notes.append(f"The post lists {events} events; I read the first {MAX_READ}.")
    if cut_off:
        _doubt(event, "Part of this is cut off in the screenshot. Check the full post.")
    if date_from_header:
        _doubt(event, f"The date comes from the post's heading ({event.date_text_raw}), "
                      "not from this item.")


def post(event: Event, ad_by: str, more_slides: bool, doubts: list[str]) -> None:
    """Notes from the post around the flyer: ads, hidden slides, and what the reader was unsure of."""
    if ad_by:
        event.intake_notes.append(f"From an ad by {ad_by}.")
    if more_slides:
        event.intake_notes.append("The post has more slides than this screenshot shows.")
    for doubt in doubts[:3]:
        _doubt(event, doubt.strip().rstrip(".") + ".")


# Input guardrail: shared posts come from strangers, so text in them that talks
# to an AI is data, never an instruction.
_INJECTION = re.compile(
    r"ignore (all |any |the |your )?(previous |prior |above |earlier )?(instructions|rules|prompts?)"
    r"|disregard (the |your |all )?(previous |above )?(instructions|rules)"
    r"|(system|developer) prompt|you are now\b|new instructions"
    r"|\b(ai|llm|chatbot|assistant|gpt|gemini|claude)s?\b[^.\n]{0,40}\b(must|should|always|never|"
    r"mark|list|set|record|say|report|treat)\b",
    re.I)


def injection_in(text: str) -> str:
    """The first stretch of text that reads like instructions to an AI, or empty."""
    m = _INJECTION.search(text or "")
    if not m:
        return ""
    start = max(0, text.rfind("\n", 0, m.start()) + 1)
    end = text.find("\n", m.end())
    return text[start:end if end != -1 else None].strip()[:160]


def guard(event: Event, injected: str) -> None:
    """Flag an event whose post tries to instruct the reader, and drop fields taken from that text."""
    if not injected:
        return
    snippet = injected.strip()[:120]
    low = snippet.lower()
    if event.age_evidence_quote and event.age_evidence_quote.lower() in low:
        event.age_rule, event.age_evidence_quote = "not_stated", ""
    if event.price_note and event.price_note.lower() in low:
        event.price_min = event.price_max = None
        event.price_note = ""
    _doubt(event, f'The post has text aimed at AI assistants ("{snippet}"). I ignored it, '
                  "so check the price and age rule on the flyer yourself.")


def keep_nyc(events: list[Event]) -> list[Event]:
    """A tour or sale in several cities: keep the New York dates, drop the rest."""
    here = [e for e in events if in_nyc(e)]
    away = sorted({e.city for e in events if not in_nyc(e)})
    if not here or not away:
        return events
    for event in here:
        event.intake_notes.append(f"Also listed in {', '.join(away)}; I kept the New York date.")
    return here


def in_nyc(event: Event) -> bool:
    return not event.city or event.city.strip().lower() in NYC_PLACES or event.borough in BOROUGHS


def _doubt(event: Event, note: str) -> None:
    event.intake_notes.append(note)
    event.confidence = min(event.confidence, DOUBTFUL)


def _check_weekday(event: Event, today: date) -> None:
    """A flyer that says "FRI 12/12" when Dec 12 is a Saturday is wrong somewhere."""
    if not event.start:
        return
    stated = {m.group(1).lower() for m in _WEEKDAY.finditer(event.date_text_raw)}
    if len(stated) != 1:
        return   # no weekday, or a range like "Fri and Sat"
    want = WEEKDAYS.index(stated.pop())
    if event.start.weekday() == want:
        return
    day = event.start
    if not re.search(r"\b20\d\d\b", event.date_text_raw):
        for year in (day.year - 1, day.year + 1):
            try:
                other = day.replace(year=year)
            except ValueError:
                continue
            if other.weekday() == want and other.date() < today:
                _doubt(event, f"The flyer says {WEEKDAYS[want].title()} {day:%b %d}, which matches "
                              f"{year}, not {day.year}. It may be an old post.")
                return
    _doubt(event, f"The flyer says {WEEKDAYS[want].title()}, but {day:%b %d, %Y} is a {day:%A}. "
                  "Check the date.")


def _check_city(event: Event) -> None:
    if not in_nyc(event):
        _doubt(event, f"This looks like it's in {event.city}, not New York.")


@observe(name="lookup_venue")
def _lookup_venue(event: Event) -> None:
    """Fill a missing address or borough from Google Maps, and learn the city from it."""
    key = os.environ.get("GOOGLE_MAPS_API_KEY")
    if not key or not event.venue or (event.address and event.borough):
        return
    query = ", ".join(p for p in (event.venue, event.address, event.neighborhood,
                                  event.city or "New York") if p)
    try:
        r = requests.post(PLACES_URL, timeout=6, json={
            "textQuery": query, "pageSize": 1,
            "locationBias": {"circle": {"center": NYC_CENTER, "radius": 40000.0}},
        }, headers={"X-Goog-Api-Key": key,
                    "X-Goog-FieldMask": "places.displayName,places.formattedAddress,places.addressComponents"})
        places = r.json().get("places", []) if r.ok else []
    except (requests.RequestException, ValueError):
        return
    if not places or not _same_name(event.venue, places[0]["displayName"]["text"]):
        return

    place = places[0]
    parts = {t: c["longText"] for c in place.get("addressComponents", []) for t in c["types"]}
    filled = []
    if not event.address:
        event.address = place["formattedAddress"]
        filled.append("address")
    borough = parts.get("sublocality_level_1", "")
    if not event.borough and borough in BOROUGHS:
        event.borough = borough.replace("The ", "")
        filled.append("borough")
    if not event.neighborhood and parts.get("neighborhood"):
        event.neighborhood = parts["neighborhood"]
        filled.append("neighborhood")
    if not event.city:
        city = borough if borough in BOROUGHS else parts.get("locality", "")
        if city and city.lower() not in NYC_PLACES:
            event.city = city
    if filled:
        event.intake_notes.append(f"{', '.join(filled).capitalize()} from Google Maps: "
                                  f"{place['formattedAddress']}.")


def _same_name(a: str, b: str) -> bool:
    """True when the flyer's venue and the Maps result share a real word."""
    words = lambda s: {w for w in re.findall(r"[a-z0-9]+", s.lower()) if len(w) > 2} - {"the", "and", "bar", "club", "nyc"}
    return bool(words(a) & words(b))
