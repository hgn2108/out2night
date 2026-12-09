"""Background re-checker. Owner: Person B.

Cloud Scheduler calls POST /stash/recheck every 3 hours. Each run re-checks the
upcoming stashed events that have gone longest without a check, and leaves a
notice in the user's inbox when a listing now disagrees with what they saved
(sold out, moved, price or age rule changed) or when an event is coming up
within a day. POST /stash/recheck/mine runs the same pass on one user's stash.
"""

import uuid
from datetime import timedelta

from schemas import Event
from stash import store
from stash.critic import fill_missing, verify
from stash.verdict import now_nyc
from tracing import observe, propagate_attributes

HORIZON = timedelta(days=14)      # only events coming up soon are worth re-checking
STALE = timedelta(hours=12)       # skip events checked more recently than this
SOON = timedelta(hours=30)        # "coming up" notice for events starting within this
PER_RUN = 8                       # each check takes 10 to 20 seconds; Cloud Run allows 300
PER_USER_RUN = 3                  # a run-now from the drawer should finish in under a minute


def due(events: list[Event], now, stale: timedelta = STALE) -> list[Event]:
    """Upcoming events whose last check is stale, least recently checked first."""
    upcoming = [e for e in events if e.start and now <= e.start <= now + HORIZON
                and (e.checked_at is None or now - e.checked_at.replace(tzinfo=None) >= stale)]
    return sorted(upcoming, key=_staleness)


def _staleness(event: Event):
    return (event.checked_at is not None, event.checked_at or event.start)


@observe(name="recheck_sweep")
def sweep(limit: int = PER_RUN) -> dict:
    """Re-check the stalest upcoming events across every user."""
    now = now_nyc()
    users = store.list_users()
    notices = sum(_coming_up(user, now) for user in users)
    queue = sorted(((u, e) for u in users for e in due(store.list_stash(u), now)),
                   key=lambda pair: _staleness(pair[1]))
    for user, event in queue[:limit]:
        with propagate_attributes(user_id=user):
            notices += _recheck(user, event)
    return {"checked": min(len(queue), limit), "waiting": max(len(queue) - limit, 0), "notices": notices}


@observe(name="recheck_user")
def sweep_user(user: str) -> dict:
    """Run now for one user. Re-checks anything not checked in the last hour."""
    now = now_nyc()
    notices = _coming_up(user, now)
    queue = due(store.list_stash(user), now, stale=timedelta(hours=1))
    for event in queue[:PER_USER_RUN]:
        notices += _recheck(user, event)
    return {"checked": min(len(queue), PER_USER_RUN), "waiting": max(len(queue) - PER_USER_RUN, 0),
            "notices": notices}


def _coming_up(user: str, now) -> int:
    """One notice per event that starts within SOON, so saved plans aren't forgotten."""
    added = 0
    for event in store.list_stash(user):
        if event.start and now <= event.start <= now + SOON:
            day = "Today" if event.start.date() == now.date() else "Tomorrow"
            added += store.add_notice(user, _notice(
                f"soon-{event.id}", event, "Coming up",
                [f"{day} at {event.start:%-I:%M %p}" + (f", {event.venue}" if event.venue else "") + "."]))
    return added


def _recheck(user: str, event: Event) -> int:
    result = verify(event)
    if result.status == "unverified":   # the search failed; try again next run
        return 0
    was = event.verify_status
    event.verify_status = result.status
    event.checked_at = result.checked_at
    fill_missing(event, result)
    store.save_event(user, event)
    # Only a listing that disagrees is news. Not finding one is common for small
    # shows and would fill the inbox.
    if result.status != "conflict" or was == "conflict":
        return 0
    return store.add_notice(user, _notice(uuid.uuid4().hex[:12], event, "Changed since you saved it",
                                          result.diffs, result.official_url))


def _notice(notice_id: str, event: Event, kind: str, lines: list[str], url: str = "") -> dict:
    return {"id": notice_id, "event_id": event.id, "kind": kind, "title": event.title,
            "lines": lines, "url": url, "created_at": now_nyc().isoformat(), "read": False}
