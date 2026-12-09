"""Event search across sources. Owner: Person A.

For now this searches fixtures/events.json. A4 replaces it with the parallel
fan-out over Ticketmaster, NYC Open Data and search grounding, and keeps the
fixtures as the fallback when a source fails.
"""

import json
import re
from pathlib import Path

from schemas import Constraints, Event

_FIXTURES = Path(__file__).parent.parent / "fixtures" / "events.json"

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


def search_events(query: str, constraints: Constraints | None = None) -> list[Event]:
    """Return events matching a typed request, normalized to the Event schema."""
    events = [Event(**e) for e in json.loads(_FIXTURES.read_text())]
    return [e for e in events if matches_query(e, query)]


def wanted_categories(query: str) -> set[str]:
    words = re.findall(r"[a-z-]+", query.lower())
    return {CATEGORY_WORDS[w] for w in words if w in CATEGORY_WORDS}


def matches_query(event: Event, query: str) -> bool:
    """True when the request names no category, or names this event's category."""
    wanted = wanted_categories(query)
    if not wanted:
        return True
    tag_categories = {CATEGORY_WORDS.get(t.lower()) for t in event.vibe_tags}
    return event.category in wanted or bool(tag_categories & wanted)