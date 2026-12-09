"""Event search across sources. Owner: Person A.

Stub: returns fixture events so Lane B can build against it. Replace with the
parallel fan-out over Ticketmaster, NYC Open Data and search grounding.
"""

import json
from pathlib import Path

from schemas import Constraints, Event

_FIXTURES = Path(__file__).parent.parent / "fixtures" / "events.json"


def search_events(query: str, constraints: Constraints | None = None) -> list[Event]:
    """Return events matching a typed request, normalized to the Event schema."""
    return [Event(**e) for e in json.loads(_FIXTURES.read_text())]
