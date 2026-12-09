"""Output guardrail: the last check before a plan leaves. Owner: Person A.

Plain code, no LLM. An itinerary is dropped, with the reason recorded, when:
- an event is 21+ and anyone in the group is under 21,
- an event's age rule is not stated and anyone is under 21,
- an event is 18+ and anyone is under 18,
- the total per person is over the budget,
- an event has no source link and did not come from the user's stash.

The planner already filters on the same rules; this runs again on its output so
a planner bug can never send an unsafe plan.
"""

from schemas import Constraints, Event, Itinerary
from tracing import observe


def age_problem(event: Event, youngest: int | None) -> str | None:
    """Why the group can't go on age grounds, or None if they can."""
    if youngest is None:
        youngest = 18   # nobody gave an age: be careful
    if event.age_rule == "21_plus" and youngest < 21:
        return f"21+ and the youngest of you is {youngest}"
    if event.age_rule == "not_stated" and youngest < 21:
        return f"age rule not stated and the youngest of you is {youngest}"
    if event.age_rule == "18_plus" and youngest < 18:
        return f"18+ and the youngest of you is {youngest}"
    return None


@observe(name="guardrail")
def enforce(itineraries: list[Itinerary], constraints: Constraints,
            events: list[Event]) -> tuple[list[Itinerary], list[str]]:
    """Return the itineraries that pass, and one line per itinerary removed."""
    by_id = {e.id: e for e in events}
    youngest = constraints.youngest_age
    kept, removed = [], []

    for it in itineraries:
        problems = []
        for stop in it.stops:
            if stop.kind != "event":
                continue
            event = by_id.get(stop.event_id or "")
            if event is None:
                problems.append(f"{stop.title}: unknown event")
                continue
            if why := age_problem(event, youngest):
                problems.append(f"{event.title}: {why}")
            if not event.source_url and not stop.from_stash:
                problems.append(f"{event.title}: no source link")
        budget = constraints.budget_per_person
        if budget is not None and it.total_per_person > budget + 0.005:
            problems.append(f"${it.total_per_person:.2f} per person is over the ${budget:.0f} budget")

        if problems:
            removed.append(f"{it.label} plan removed: " + "; ".join(problems))
        else:
            kept.append(it)
    return kept, removed