"""Background re-checker. Owner: Person B.

Cloud Scheduler calls POST /stash/recheck every few hours. Each run re-checks
the upcoming stashed events that have gone longest without a check, and leaves
a notice in the user's inbox when a listing now disagrees with what they saved
(sold out, moved, price or age rule changed).
"""

import uuid
from datetime import timedelta

from schemas import Event
from stash import store
from stash.critic import verify
from stash.verdict import now_nyc
from tracing import observe, propagate_attributes

HORIZON = timedelta(days=14)      # only events coming up soon are worth re-checking
STALE = timedelta(hours=12)       # skip events checked more recently than this
PER_RUN = 8                       # each check takes 10 to 20 seconds; Cloud Run allows 300


def due(events: list[Event], now) -> list[Event]:
    """Upcoming events whose last check is stale, least recently checked first."""
    upcoming = [e for e in events if e.start and now <= e.start <= now + HORIZON
                and (e.checked_at is None or now - e.checked_at.replace(tzinfo=None) >= STALE)]
    return sorted(upcoming, key=lambda e: (e.checked_at is not None, e.checked_at or e.start))


@observe(name="recheck_sweep")
def sweep(limit: int = PER_RUN) -> dict:
    now = now_nyc()
    queue = [(user, e) for user in store.list_users() for e in due(store.list_stash(user), now)]
    queue.sort(key=lambda pair: (pair[1].checked_at is not None, pair[1].checked_at or pair[1].start))
    notices = 0
    for user, event in queue[:limit]:
        with propagate_attributes(user_id=user):
            notices += _recheck(user, event)
    return {"checked": min(len(queue), limit), "waiting": max(len(queue) - limit, 0), "notices": notices}


def _recheck(user: str, event: Event) -> int:
    result = verify(event)
    if result.status == "unverified":   # the search failed; try again next run
        return 0
    was = event.verify_status
    event.verify_status = result.status
    event.checked_at = result.checked_at
    store.save_event(user, event)
    # Only a listing that disagrees is news. Not finding one is common for small
    # shows and would fill the inbox.
    if result.status != "conflict" or was == "conflict":
        return 0
    store.add_notice(user, {
        "id": uuid.uuid4().hex[:12],
        "event_id": event.id,
        "title": event.title,
        "lines": result.diffs,
        "url": result.official_url,
        "created_at": now_nyc().isoformat(),
        "read": False,
    })
    return 1
