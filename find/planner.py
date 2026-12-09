"""Night planner and group mode. Owner: Person A.

1. Pool: stash items and search results, without duplicates.
2. Filter on every member: drop events outside the date window, events the
   youngest member can't get into, and events that don't fit the budget
   (ticket plus at least a cheap bite). Each drop is recorded with its reason.
3. Score what's left: stash items first, then place match, then price.
4. Build two or three itineraries around different events: the best match
   (a stash item when one fits), the cheapest, and one more. Each has dinner
   (the Project 1 agent as a tool), the event, and a total per person.
5. Run the output guardrail on the result.
"""

from concurrent.futures import ThreadPoolExecutor

from find.dinner import CHEAP_EATS, dinner_stop, dinner_time
from find.guardrail import age_problem, enforce
from schemas import Constraints, Event, Itinerary, Stop

MAX_PLANS = 3


def plan_night(events: list[Event], constraints: Constraints,
               stash_ids: set[str] | None = None) -> list[Itinerary]:
    """Build two or three alternative itineraries from the given events."""
    plans, removed = plan_with_removed(events, constraints, stash_ids)
    if plans:
        plans[0].removed = removed
    return plans


def plan_with_removed(events: list[Event], constraints: Constraints,
                      stash_ids: set[str] | None = None) -> tuple[list[Itinerary], list[str]]:
    """Same as plan_night, but also returns one line per event or plan removed."""
    stash_ids = stash_ids if stash_ids is not None else {
        e.id for e in events if e.source_type in ("screenshot", "link", "text")}
    pool = _dedupe(events)
    candidates, removed = _filter(pool, constraints)
    ranked = sorted(candidates, key=lambda e: _score(e, constraints, stash_ids), reverse=True)
    picks = _pick(ranked, stash_ids)

    with ThreadPoolExecutor(max_workers=MAX_PLANS) as pool_exec:
        built = list(pool_exec.map(lambda p: _itinerary(p[0], p[1], constraints, stash_ids), picks))
    plans = [p for p in built if p is not None]

    plans, guard_removed = enforce(plans, constraints, pool)
    return plans, removed + guard_removed


def _dedupe(events: list[Event]) -> list[Event]:
    seen, out = set(), []
    for e in events:
        key = (e.title.lower().strip(), e.start.date() if e.start else None, e.venue.lower())
        if e.id in seen or key in seen:
            continue
        seen.update({e.id, key})
        out.append(e)
    return out


def _event_cost(e: Event) -> float | None:
    if e.price_max is not None:
        return e.price_max
    return e.price_min


def _filter(events: list[Event], c: Constraints) -> tuple[list[Event], list[str]]:
    kept, removed = [], []
    for e in events:
        if e.start is None:
            continue                                   # no date: can't plan around it
        if c.window_start and e.start < c.window_start:
            continue
        if c.window_end and e.start > c.window_end:
            continue
        if c.borough and e.borough and e.borough != c.borough:
            continue
        if why := age_problem(e, c.youngest_age):
            removed.append(f"{e.title}: {why}")
            continue
        cost = _event_cost(e)
        if c.budget_per_person is not None:
            if cost is None:
                removed.append(f"{e.title}: price not stated, can't check the ${c.budget_per_person:.0f} budget")
                continue
            if cost + CHEAP_EATS > c.budget_per_person:
                removed.append(f"{e.title}: ${cost:.0f} ticket leaves no room for food "
                               f"in ${c.budget_per_person:.0f}")
                continue
        kept.append(e)
    return kept, removed


def _score(e: Event, c: Constraints, stash_ids: set[str]) -> float:
    score = 0.0
    if e.id in stash_ids:
        score += 3
    if e.source_name == "fixture":
        score -= 2
    if c.neighborhood and e.neighborhood.lower() == c.neighborhood.lower():
        score += 2
    if c.borough and e.borough == c.borough:
        score += 1
    cost = _event_cost(e) or 0
    if c.budget_per_person:
        score += 1 - min(cost / c.budget_per_person, 1)    # cheaper leaves more for dinner
    return score


def _pick(ranked: list[Event], stash_ids: set[str]) -> list[tuple[Event, str]]:
    """Up to three different events, each with a label."""
    if not ranked:
        return []
    picks: list[tuple[Event, str]] = []
    best = ranked[0]
    picks.append((best, "From your stash" if best.id in stash_ids else "Best match"))
    rest = [e for e in ranked if e.id != best.id]
    if rest:
        cheapest = min(rest, key=lambda e: (_event_cost(e) or 0, -ranked.index(e)))
        picks.append((cheapest, "Cheapest"))
        rest = [e for e in rest if e.id != cheapest.id]
    if rest:
        picks.append((rest[0], "Another option"))
    return picks[:MAX_PLANS]


def _itinerary(e: Event, label: str, c: Constraints, stash_ids: set[str]) -> Itinerary | None:
    from_stash = e.id in stash_ids
    cost = _event_cost(e) or 0.0
    left = None if c.budget_per_person is None else c.budget_per_person - cost
    when = dinner_time(e.start)
    # The cheapest plan keeps dinner at $; the others spend what the budget allows.
    dinner = dinner_stop(e.neighborhood, e.borough, left, when,
                         max_level=1 if label == "Cheapest" else 4)
    if dinner is None:
        return None

    event_stop = Stop(kind="event", title=e.title, start=e.start, cost_per_person=cost,
                      detail=_event_detail(e), event_id=e.id, from_stash=from_stash)
    stops = [dinner, event_stop] if dinner.start and e.start and dinner.start < e.start \
        else [event_stop, dinner]
    total = round(sum(s.cost_per_person for s in stops), 2)
    return Itinerary(label=label, reason=_reason(e, label, total, c, from_stash),
                     stops=stops, total_per_person=total)


def _event_detail(e: Event) -> str:
    parts = [e.venue, e.neighborhood]
    if e.price_note:
        parts.append(e.price_note)
    parts.append(e.source_url or f"saved from {e.source_name or e.source_type}")
    return " · ".join(p for p in parts if p)


def _reason(e: Event, label: str, total: float, c: Constraints, from_stash: bool) -> str:
    age = {"all_ages": "all ages", "18_plus": "18+", "21_plus": "21+"}.get(e.age_rule)
    who = f"all {len(c.members)} of you" if len(c.members) > 1 else "you"
    bits = ["You saved this one" if from_stash else f"{e.category or 'event'} in {e.neighborhood}"]
    bits.append(f"{age}, so {who} can go" if age else "age rule not stated, check at the door")
    bits.append(f"${total:.0f} each with food")
    if label == "Cheapest":
        bits.append("the cheapest night that fits")
    text = "; ".join(bits)
    return text[0].upper() + text[1:] + "."