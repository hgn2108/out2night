"""Check an event against its official listing. Owner: Person B.

Stub: reports every event as unverified. Lane A's guardrail must treat an
unverified age rule as unsafe for under-21 groups.
"""

from schemas import Event, Verdict


def verify(event: Event) -> Verdict:
    """Return whether the event's date, price and age rule match its official listing."""
    return Verdict(event_id=event.id, status="unverified")
