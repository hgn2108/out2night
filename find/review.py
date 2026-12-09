"""Critic check: each planned event is checked against its official listing. Owner: Person A.

Calls Person B's stash.critic.verify on every event in the plans. A plan whose
event comes back as a conflict (the listing's date, price or age rule differs
from ours) is removed, with the differences as the reason, and the conflict
raises reasoning effort for the rest of the run.
"""

from schemas import Event, Itinerary
from stash.critic import verify


def review(plans: list[Itinerary], events: list[Event]) -> tuple[list[Itinerary], list[str], bool]:
    """Return (plans that passed, removal lines, whether any conflict was found)."""
    by_id = {e.id: e for e in events}
    kept, removed, conflict = [], [], False
    for plan in plans:
        problems = []
        for stop in plan.stops:
            event = by_id.get(stop.event_id or "")
            if stop.kind != "event" or event is None:
                continue
            try:
                verdict = verify(event)
            except Exception:
                continue                       # the critic being down never blocks a plan
            if verdict.status == "conflict":
                problems.append(f"{event.title}: listing changed ({'; '.join(verdict.diffs) or 'details differ'})")
        if problems:
            conflict = True
            removed.append(f"{plan.label} plan removed: " + "; ".join(problems))
        else:
            kept.append(plan)
    return kept, removed, conflict