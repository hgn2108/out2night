"""Pairings: two saved events that make one night out. Owner: Person B.

Two upcoming stash items pair up when the second starts 1.5 to 5 hours after
the first, both are in New York, the whole group can get into both, and the
walk between them is short. Venues are placed with Google Maps and the walk is
estimated from the straight-line distance with a detour factor.
"""

import math
import os
from datetime import datetime, timedelta
from itertools import combinations

import requests

from schemas import Event
from stash.checks import NYC_CENTER, PLACES_URL, in_nyc
from stash.verdict import MIN_AGE, now_nyc
from tracing import observe

MIN_GAP = timedelta(hours=1, minutes=30)   # time for the first event
MAX_GAP = timedelta(hours=5)
MAX_WALK = 20                              # minutes
WALK_KMH = 4.8
DETOUR = 1.3                               # streets are longer than a straight line


@observe(name="pairings")
def pairings(events: list[Event], youngest_age: int | None = None,
             now: datetime | None = None) -> list[dict]:
    """Saved events that work as one night, soonest first."""
    now = now or now_nyc()
    ok = [e for e in events if e.start and e.start >= now and in_nyc(e)
          and (e.venue or e.address) and _allowed(e, youngest_age)]
    ok.sort(key=lambda e: e.start)
    pairs = []
    for first, then in combinations(ok, 2):
        if not MIN_GAP <= then.start - first.start <= MAX_GAP:
            continue
        minutes = walk_minutes(first, then)
        if minutes is None or minutes > MAX_WALK:
            continue
        walk = "Same venue" if minutes == 0 else f"{minutes}-minute walk"
        pairs.append({
            "first": first.id, "then": then.id, "walk_minutes": minutes,
            "line": f"{first.title} at {_time(first.start)}, then {then.title} at "
                    f"{_time(then.start)}. {walk}.",
            "night": f"{first.start:%a %b} {first.start.day}",
        })
    return pairs


def walk_minutes(a: Event, b: Event) -> int | None:
    pa, pb = _place(_query(a)), _place(_query(b))
    if not pa or not pb:
        return None
    if pa == pb:
        return 0
    km = _km(pa, pb) * DETOUR
    return max(1, round(km / WALK_KMH * 60))


def _allowed(event: Event, youngest_age: int | None) -> bool:
    need = MIN_AGE.get(event.age_rule)
    return not (need and youngest_age is not None and youngest_age < need)


def _query(e: Event) -> str:
    return ", ".join(p for p in (e.venue, e.address, e.city or "New York") if p)


_places: dict[str, tuple[float, float]] = {}   # found venues only, so a failed lookup is retried


def _place(query: str) -> tuple[float, float] | None:
    """Latitude and longitude of a venue from Google Maps."""
    if query in _places:
        return _places[query]
    key = os.environ.get("GOOGLE_MAPS_API_KEY")
    if not key:
        return None
    try:
        r = requests.post(PLACES_URL, timeout=6, json={
            "textQuery": query, "pageSize": 1,
            "locationBias": {"circle": {"center": NYC_CENTER, "radius": 40000.0}},
        }, headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": "places.location"})
        loc = r.json()["places"][0]["location"] if r.ok else None
    except (requests.RequestException, ValueError, KeyError, IndexError):
        return None
    if not loc:
        return None
    _places[query] = (round(loc["latitude"], 5), round(loc["longitude"], 5))
    return _places[query]


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def _time(t: datetime) -> str:
    return t.strftime("%-I:%M %p").replace(":00 ", " ")
