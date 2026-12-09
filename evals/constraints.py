"""Hard-constraint check on the planner.

    uv run python -m evals.constraints

Runs plan_night on the fixture events for a set of group requests and counts
itineraries that break a hard rule: an event too old for the youngest member,
an event with no stated age rule for an under-21 group, over budget, outside
the date window, already over, or not among the events it was given.
"""

import json
from datetime import datetime
from pathlib import Path

from find.planner import plan_night
from schemas import Constraints, Event, Itinerary, Member
from stash.verdict import MIN_AGE

ROOT = Path(__file__).parent.parent
EVENTS = [Event(**e) for f in ("events.json", "stash.json")
          for e in json.loads((ROOT / "fixtures" / f).read_text())]
NOW = datetime(2026, 12, 10, 12, 0)   # fixed so the fixture dates stay in the future


def group(*ages: int, budget: float | None, start: str, end: str, borough: str = "") -> Constraints:
    return Constraints(members=[Member(age=a) for a in ages], budget_per_person=budget,
                       window_start=datetime.fromisoformat(start), window_end=datetime.fromisoformat(end),
                       borough=borough)


CASES = {
    "4 of us, one is 20, $40 each, Saturday":
        group(20, 22, 23, 24, budget=40, start="2026-12-12T00:00", end="2026-12-13T04:00"),
    "21+ comedy in Brooklyn under $30 this Friday":
        group(23, budget=30, start="2026-12-11T00:00", end="2026-12-12T04:00", borough="Brooklyn"),
    "two 19-year-olds, $15 each, Saturday":
        group(19, 19, budget=15, start="2026-12-12T00:00", end="2026-12-13T04:00"),
    "free things Saturday afternoon":
        group(22, 22, budget=0, start="2026-12-12T10:00", end="2026-12-12T18:00"),
    "two 25-year-olds, $60 each, Saturday night":
        group(25, 26, budget=60, start="2026-12-12T17:00", end="2026-12-13T04:00"),
}


def violations(plan: Itinerary, c: Constraints, by_id: dict[str, Event]) -> list[str]:
    found = []
    youngest = c.youngest_age
    if c.budget_per_person is not None and plan.total_per_person > c.budget_per_person + 0.01:
        found.append(f"over budget: ${plan.total_per_person:g} > ${c.budget_per_person:g}")
    for stop in plan.stops:
        if stop.kind != "event":
            continue
        event = by_id.get(stop.event_id or "")
        if event is None:
            found.append(f"{stop.title}: not one of the given events")
            continue
        min_age = MIN_AGE.get(event.age_rule)
        if youngest is not None and min_age and youngest < min_age:
            found.append(f"{event.title}: {event.age_rule} with a {youngest}-year-old")
        if youngest is not None and youngest < 21 and event.age_rule == "not_stated":
            found.append(f"{event.title}: age rule not stated with a {youngest}-year-old")
        if event.start and event.start < NOW:
            found.append(f"{event.title}: already over")
        if event.start and c.window_start and c.window_end and not c.window_start <= event.start <= c.window_end:
            found.append(f"{event.title}: outside the date window")
    return found


def main() -> None:
    by_id = {e.id: e for e in EVENTS}
    plans = broken = 0
    for name, c in CASES.items():
        result = plan_night(EVENTS, c)
        plans += len(result)
        print(f"{name}: {len(result)} itinerar{'y' if len(result) == 1 else 'ies'}")
        for plan in result:
            bad = violations(plan, c, by_id)
            broken += bool(bad)
            print(f"  {plan.label:<18} ${plan.total_per_person:<6g} {'ok' if not bad else '; '.join(bad)}")
        if len(result) < 2:
            print("  fewer than two itineraries")
    if plans:
        print(f"\nViolation rate: {broken}/{plans} itineraries ({broken / plans:.0%}), target 0%")
    else:
        print("\nThe planner returned no itineraries, so there is nothing to score yet.")


if __name__ == "__main__":
    main()
