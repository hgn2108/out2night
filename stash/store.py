"""Per-user stash of saved events. Owner: Person B.

Stub: serves fixture stash items from memory so Lane A can plan against it.
Replace with Firestore.
"""

import json
from pathlib import Path

from schemas import Event

_FIXTURES = Path(__file__).parent.parent / "fixtures" / "stash.json"
_mem: dict[str, list[Event]] = {}


def _load(user: str) -> list[Event]:
    if user not in _mem:
        _mem[user] = [Event(**e) for e in json.loads(_FIXTURES.read_text())]
    return _mem[user]


def list_stash(user: str) -> list[Event]:
    """All events the user has saved."""
    return list(_load(user))


def save_event(user: str, event: Event) -> Event:
    """Add an event to the user's stash, replacing any with the same id."""
    items = [e for e in _load(user) if e.id != event.id]
    items.append(event)
    _mem[user] = items
    return event


def delete_event(user: str, event_id: str) -> None:
    _mem[user] = [e for e in _load(user) if e.id != event_id]
