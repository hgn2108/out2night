"""How long each friend takes to get to a night plan and back home. Owner: Person B.

Each friend sets where they are coming from (a neighborhood or address). For
each plan, Google Maps transit directions give the trip to the first stop,
arriving on time, and the trip home from the last stop when the night ends.
Saved events have no end time, so the night is taken to end three hours after
the last event starts. A long trip either way is flagged, since that is what
usually decides whether a friend comes.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
FIELDS = "routes.duration,routes.legs.steps.transitDetails.transitLine.nameShort"
NIGHT_LENGTH = timedelta(hours=3)
LONG_TRIP = 60            # minutes; longer than this gets flagged
MAX_FRIENDS = 8
NYC = ZoneInfo("America/New_York")


def for_plan(friends: list[dict], meet_at: str, meet_time: datetime,
             leave_from: str, leave_time: datetime) -> list[dict]:
    """Trip there and back for each friend. Friends without a starting place are skipped."""
    friends = [f for f in friends if (f.get("start") or "").strip()][:MAX_FRIENDS]
    with ThreadPoolExecutor(max_workers=8) as pool:
        there = list(pool.map(lambda f: _route(_area(f["start"]), meet_at, arrive=meet_time), friends))
        home = list(pool.map(lambda f: _route(leave_from, _area(f["start"]), depart=leave_time), friends))
    out = []
    for f, go, back in zip(friends, there, home):
        flags = []
        if go is None:
            flags.append("no transit route found to get there")
        elif go["minutes"] > LONG_TRIP:
            flags.append(f"{go['minutes']} minutes to get there")
        if back is None:
            flags.append("no transit home at that hour, plan on a cab")
        elif back["minutes"] > LONG_TRIP:
            flags.append(f"{back['minutes']} minutes home at {_clock(leave_time)}, a cab may be easier")
        out.append({"name": f.get("name") or "Friend", "start": f["start"],
                    "there": go, "home": back, "flags": flags})
    return out


def _area(text: str) -> str:
    """'Astoria' means Astoria, Queens, not Astoria, Oregon."""
    text = text.strip()
    return text if "," in text or "ny" in text.lower().split() else f"{text}, New York, NY"


_cache: dict[tuple, dict | None] = {}


def _route(origin: str, destination: str, arrive: datetime | None = None,
           depart: datetime | None = None) -> dict | None:
    """Transit minutes and the lines taken, or None when Maps has no route."""
    when = arrive or depart
    if when and when.tzinfo is None:
        when = when.replace(tzinfo=NYC)         # saved times are New York local time
    key = (origin, destination, when, bool(arrive))
    if key in _cache:
        return _cache[key]
    api_key = os.environ.get("GOOGLE_MAPS_API_KEY")
    if not api_key:
        return None
    body = {"origin": {"address": origin}, "destination": {"address": destination},
            "travelMode": "TRANSIT"}
    if when and when > datetime.now(timezone.utc):
        body["arrivalTime" if arrive else "departureTime"] = _rfc3339(when)
    try:
        r = requests.post(ROUTES_URL, json=body, timeout=8,
                          headers={"X-Goog-Api-Key": api_key, "X-Goog-FieldMask": FIELDS})
        routes = r.json().get("routes", []) if r.ok else []
    except (requests.RequestException, ValueError):
        return None                     # not cached, so a network blip is retried
    result = None
    if routes:
        route = routes[0]
        lines = []
        for leg in route.get("legs", []):
            for step in leg.get("steps", []):
                name = ((step.get("transitDetails") or {}).get("transitLine") or {}).get("nameShort")
                if name and name not in lines:
                    lines.append(name)
        result = {"minutes": round(int(route["duration"].rstrip("s")) / 60), "lines": lines}
    _cache[key] = result
    return result


def _rfc3339(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clock(t: datetime) -> str:
    return t.strftime("%-I:%M %p").replace(":00", "")
