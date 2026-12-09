"""Night plans built around saved events: food or drinks first, then the event. Owner: Person B.

For each upcoming saved event in New York, find a well-rated place within a
short walk of the venue that is open when the group would get there: dinner
about two hours before an evening event, or drinks before a late one. Bars are
only suggested when everyone in the group is 21 or older. Two saved events that
pair up (stash/pairings.py) become one plan with the stop before the first.

Places come from Google Maps, searched inside a circle around the venue.
Dinner cost per person uses the Project 1 estimate_total_cost tool, which adds
NYC tax and tip. When the user has listed friends and where they are coming
from, each plan also has everyone's transit time there and home (stash/travel.py).
"""

import math
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import requests

from schemas import Event
from stash import travel
from stash.checks import PLACES_URL, in_nyc
from stash.pairings import _km, _place, _query, _time, pairings, walk_minutes
from stash.verdict import MIN_AGE, now_nyc
from tools import PRICE_ENUMS, PRICE_FROM_ENUM, estimate_total_cost
from tracing import observe

HORIZON = timedelta(days=14)
RADIUS_M = 700.0          # about a 10-minute walk
MIN_RATING = 4.2
MIN_REVIEWS = 100
DEFAULT_LEVEL = 2         # $$ when the group has not set a budget
DRINKS = 30.0             # two drinks with tip, per person (estimate)
FIELDS = ",".join(["places.displayName", "places.formattedAddress", "places.rating",
                   "places.userRatingCount", "places.priceLevel", "places.googleMapsUri",
                   "places.location", "places.regularOpeningHours.periods"])


@observe(name="night_plans")
def plans(events: list[Event], youngest_age: int | None = None, budget: float | None = None,
          now: datetime | None = None, friends: list[dict] | None = None) -> list[dict]:
    """One plan per upcoming saved event or pair of events, soonest first."""
    now = now or now_nyc()
    upcoming = [e for e in events if e.start and now <= e.start <= now + HORIZON and in_nyc(e)
                and (e.venue or e.address) and _allowed(e, youngest_age)]
    by_id = {e.id: e for e in upcoming}

    nights, used = [], set()
    for pair in pairings(upcoming, youngest_age, now):
        if pair["first"] in used or pair["then"] in used:
            continue
        used |= {pair["first"], pair["then"]}
        nights.append([by_id[pair["first"]], by_id[pair["then"]]])
    nights += [[e] for e in upcoming if e.id not in used]
    nights.sort(key=lambda n: n[0].start)

    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(lambda n: _plan(n, youngest_age, budget, friends or []), nights))


def _plan(night: list[Event], youngest_age: int | None, budget: float | None,
          friends: list[dict]) -> dict:
    first, last = night[0], night[-1]
    event_cost = sum(e.price_min or 0 for e in night)
    stop = food_stop(first, youngest_age, None if budget is None else budget - event_cost)
    if stop and stop["after"] and len(night) > 1:
        stop = None                      # the second event already fills the evening
    steps = []
    if stop and not stop["after"]:
        steps.append(_stop_line(stop, f"to {first.venue or 'the venue'}"))
    for i, e in enumerate(night):
        line = f"{e.title} at {_time(e.start)}"
        if i:
            minutes = walk_minutes(night[i - 1], e)
            line += f" ({'same venue' if minutes == 0 else f'{minutes}-minute walk'})"
        steps.append(line + ".")
    if stop and stop["after"]:
        steps.append(_stop_line(stop, f"from {last.venue or 'the venue'}"))
    known = [e.price_min for e in night if e.price_min is not None]
    before, after = stop and not stop["after"], stop and stop["after"]
    trips = travel.for_plan(
        friends,
        meet_at=stop["address"] if before else _query(first),
        meet_time=datetime.fromisoformat(stop["start"]) if before else first.start,
        leave_from=stop["address"] if after else _query(last),
        leave_time=(datetime.fromisoformat(stop["start"]) + timedelta(minutes=75)) if after
        else last.start + travel.NIGHT_LENGTH,
    ) if friends else []
    cost = (stop["cost_per_person"] if stop else 0) + sum(known)
    return {
        "night": f"{first.start:%a %b} {first.start.day}",
        "event_ids": [e.id for e in night],
        "stop": stop,
        "steps": steps,
        "cost_per_person": round(cost, 2),
        "cost_complete": len(known) == len(night),
        "travel": trips,
    }


def _stop_line(stop: dict, where: str) -> str:
    when = _time(datetime.fromisoformat(stop["start"]))
    return f"{stop['kind'].title()} at {stop['name']}, {when} ({stop['walk_minutes']}-minute walk {where})."


def food_stop(event: Event, youngest_age: int | None, budget_left: float | None) -> dict | None:
    """A food or drinks stop near the venue, open when the group would get there.

    Dinner two hours before an event at 7pm or later, and after an earlier one.
    Drinks before an event at 10pm or later, only if everyone is 21 or older.
    """
    late = event.start.hour >= 22 or event.start.hour < 5
    drinks = late and (youngest_age is None or youngest_age >= 21)
    after = not late and event.start.hour < 19
    if drinks:
        kind, start, cost, level = "drinks", event.start - timedelta(minutes=90), DRINKS, 4
    else:
        level = _level(budget_left)
        if level is None:
            return None
        kind = "dinner"
        start = event.start + timedelta(hours=2) if after else event.start - timedelta(hours=2)
        cost = estimate_total_cost(level, 1)["total"]
    if budget_left is not None and cost > budget_left:
        return None

    venue = _place(_query(event))
    if not venue:
        return None
    place = _best(_search("cocktail bar" if drinks else "restaurant", venue, level), start, venue)
    if not place:
        return None
    return {"kind": kind, "start": start.isoformat(), "after": after, **place,
            "cost_per_person": round(cost, 2),
            "cost_note": "two drinks with tip (estimate)" if drinks
                         else f"{'$' * level} dinner with tax and tip (estimate)"}


def _level(budget_left: float | None) -> int | None:
    if budget_left is None:
        return DEFAULT_LEVEL
    fits = [lvl for lvl in (1, 2, 3) if estimate_total_cost(lvl, 1)["total"] <= budget_left]
    return max(fits) if fits else None


def _allowed(event: Event, youngest_age: int | None) -> bool:
    need = MIN_AGE.get(event.age_rule)
    return not (need and youngest_age is not None and youngest_age < need)


_found: dict[tuple, list[dict]] = {}


def _search(kind: str, center: tuple[float, float], level: int) -> list[dict]:
    key = (kind, center, level)
    if key in _found:
        return _found[key]
    api_key = os.environ.get("GOOGLE_MAPS_API_KEY")
    if not api_key:
        return []
    body = {
        "textQuery": kind,
        "includedType": "bar" if kind == "cocktail bar" else "restaurant",
        "locationRestriction": {"rectangle": _box(center, RADIUS_M)},
        "maxResultCount": 10,
    }
    if kind == "restaurant":
        body["priceLevels"] = [PRICE_ENUMS[p] for p in range(1, level + 1)]
    try:
        r = requests.post(PLACES_URL, json=body, timeout=8,
                          headers={"X-Goog-Api-Key": api_key, "X-Goog-FieldMask": FIELDS})
        places = r.json().get("places", []) if r.ok else []
    except (requests.RequestException, ValueError):
        return []
    _found[key] = places
    return places


def _best(places: list[dict], when: datetime, venue: tuple[float, float]) -> dict | None:
    """Highest rated place with enough reviews that is open at that hour."""
    good = [p for p in places if (p.get("rating") or 0) >= MIN_RATING
            and (p.get("userRatingCount") or 0) >= MIN_REVIEWS and _open_at(p, when)]
    if not good:
        return None
    p = max(good, key=lambda p: (p["rating"], p["userRatingCount"]))
    loc = (p["location"]["latitude"], p["location"]["longitude"])
    level = PRICE_FROM_ENUM.get(p.get("priceLevel"))
    return {
        "name": p["displayName"]["text"],
        "address": p.get("formattedAddress", ""),
        "rating": p["rating"],
        "price": "$" * level if level else "",
        "maps_url": p.get("googleMapsUri", ""),
        "walk_minutes": max(1, round(_km(loc, venue) * 1.3 / 4.8 * 60)),
    }


def _open_at(place: dict, when: datetime) -> bool:
    """True when the place's regular hours cover this time. Unknown hours count as closed."""
    periods = (place.get("regularOpeningHours") or {}).get("periods") or []
    week = 7 * 24 * 60
    t = ((when.weekday() + 1) % 7) * 24 * 60 + when.hour * 60 + when.minute   # Google's day 0 is Sunday
    for period in periods:
        o, c = period.get("open"), period.get("close")
        if not o:
            continue
        if not c:                       # open 24 hours
            return True
        start = o["day"] * 1440 + o.get("hour", 0) * 60 + o.get("minute", 0)
        end = c["day"] * 1440 + c.get("hour", 0) * 60 + c.get("minute", 0)
        if end <= start:
            end += week                 # runs past Saturday night into Sunday
        if start <= t < end or start <= t + week < end:
            return True
    return False


def _box(center: tuple[float, float], meters: float) -> dict:
    dlat = meters / 111_320
    dlng = meters / (111_320 * math.cos(math.radians(center[0])))
    return {"low": {"latitude": center[0] - dlat, "longitude": center[1] - dlng},
            "high": {"latitude": center[0] + dlat, "longitude": center[1] + dlng}}
