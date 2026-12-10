"""Event search: parallel fan-out over three sources. Owner: Person A.

Ticketmaster, NYC Open Data and Gemini search grounding run at the same time,
each with a 10-second timeout. Results are cached for 15 minutes per source
and request. When a source fails, times out or is not configured, the matching
fixture events stand in, so a search never comes back empty because of an
outage. Every source's outcome is reported in the search status.
"""

import asyncio
import json
import re
import time
from pathlib import Path

from find import normalize, sources
from schemas import Constraints, Event
from tracing import observe

_FIXTURES = Path(__file__).parent.parent / "fixtures" / "events.json"
SOURCE_TIMEOUT = 10        # seconds per source
WEB_SEARCH_TIMEOUT = 30    # grounded search takes 14 to 20 seconds per wording
CACHE_TTL = 15 * 60        # seconds
SOURCES = {
    "ticketmaster": (sources.fetch_ticketmaster, normalize.from_ticketmaster),
    "nyc_open_data": (sources.fetch_open_data, normalize.from_open_data),
    "web_search": (sources.fetch_web_search, normalize.from_grounding),
}

# Words in a request that name a kind of event, mapped to Event.category values.
CATEGORY_WORDS = {
    "comedy": "comedy", "standup": "comedy", "stand-up": "comedy", "improv": "comedy",
    "music": "music", "concert": "music", "jazz": "music", "band": "music", "gospel": "music",
    "film": "film", "movie": "film", "cinema": "film",
    "art": "art", "museum": "art", "gallery": "art",
    "dance": "dance", "salsa": "dance",
    "club": "nightlife", "rave": "nightlife", "party": "nightlife", "karaoke": "nightlife",
    "drag": "drag", "poetry": "spoken word", "trivia": "social", "games": "social",
}

_cache: dict[tuple, tuple[float, list[Event]]] = {}


def search_events(query: str, constraints: Constraints | None = None) -> list[Event]:
    """Return events matching a typed request, normalized to the Event schema."""
    events, _ = search_with_status(query, constraints)
    return events


@observe(name="search_fan_out")
def search_with_status(query: str, constraints: Constraints | None = None
                       ) -> tuple[list[Event], dict[str, str]]:
    """Events plus one status line per source: ok (n), cached (n), skipped, timeout, error."""
    return asyncio.run(_fan_out(query, constraints))


async def _fan_out(query: str, c: Constraints | None) -> tuple[list[Event], dict[str, str]]:
    keyword = _keyword(query)
    names = list(SOURCES)
    results = await asyncio.gather(*(_run_source(n, query, keyword, c) for n in names))

    status: dict[str, str] = {}
    live: list[Event] = []
    for name, (events, line) in zip(names, results):
        status[name] = line
        live += events

    live = [e for e in _dedupe(live) if matches_query(e, query)]
    # Sample events are a fallback for an outage only: they fill in when no live
    # source answered at all (every one failed, timed out or has no key). When a
    # source answered, the plans use real events, even if there are few of them.
    answered = any(line.startswith(("ok", "cached")) for line in status.values())
    if not answered:
        fixtures = [e for e in _fixtures() if matches_query(e, query)]
        status["fixtures"] = f"added {len(fixtures)} (no live source answered)"
        live = _dedupe(live + fixtures)
    return live, status


async def _run_source(name: str, query: str, keyword: str, c: Constraints | None
                      ) -> tuple[list[Event], str]:
    window = (c.window_start, c.window_end) if c else (None, None)
    key = (name, keyword or query.lower().strip(), window)
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_TTL:
        return hit[1], f"cached ({len(hit[1])})"

    fetch, to_event = SOURCES[name]
    limit = WEB_SEARCH_TIMEOUT if name == "web_search" else SOURCE_TIMEOUT
    traced = observe(name=f"source_{name}")(fetch)     # one span per source, side by side in the trace
    try:
        raw = await asyncio.wait_for(asyncio.to_thread(traced, query, keyword, c), limit)
    except sources.SourceSkipped as e:
        return [], f"skipped: {e}"
    except asyncio.TimeoutError:
        return [], f"timeout after {limit}s"
    except Exception as e:
        return [], f"error: {describe_error(e)}"

    events = [ev for ev in (to_event(r) for r in raw) if ev is not None]
    _cache[key] = (time.monotonic(), events)
    return events, f"ok ({len(events)})"


def describe_error(e: Exception) -> str:
    """A short, readable reason: the HTTP status and the API's own message when there is one."""
    response = getattr(e, "response", None)
    if response is not None and getattr(response, "status_code", None):
        body = (response.text or "").replace("\n", " ")
        return f"HTTP {response.status_code}: {body[:120]}"
    text = str(e).replace("\n", " ")
    return f"{type(e).__name__}: {text[:120]}" if text else type(e).__name__


def _fixtures() -> list[Event]:
    return [Event(**e) for e in json.loads(_FIXTURES.read_text())]


def _dedupe(events: list[Event]) -> list[Event]:
    """Drop the same event listed by two sources (same title, day and venue)."""
    seen, out = set(), []
    for e in events:
        key = (re.sub(r"\W+", " ", e.title.lower()).strip(),
               e.start.date() if e.start else None,
               re.sub(r"\W+", " ", e.venue.lower()).strip())
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
    return out


def _keyword(query: str) -> str:
    """The first event-type word in the request, used as the sources' keyword."""
    for w in re.findall(r"[a-z-]+", query.lower()):
        if w in CATEGORY_WORDS:
            return w
    return ""


def wanted_categories(query: str) -> set[str]:
    words = re.findall(r"[a-z-]+", query.lower())
    return {CATEGORY_WORDS[w] for w in words if w in CATEGORY_WORDS}


def matches_query(event: Event, query: str) -> bool:
    """True when the request names no category, or names this event's category."""
    wanted = wanted_categories(query)
    if not wanted:
        return True
    tag_categories = {CATEGORY_WORDS.get(t.lower()) for t in event.vibe_tags}
    title_words = set(re.findall(r"[a-z-]+", event.title.lower()))
    title_hit = any(CATEGORY_WORDS.get(w) in wanted for w in title_words)
    return event.category in wanted or bool(tag_categories & wanted) or title_hit