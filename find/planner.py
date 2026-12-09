"""Night planner and group mode. Owner: Person A.

1. Pool: stash items and search results, without duplicates.
2. Filter on every member: drop events outside the date window, events the
   youngest member can't get into, and events that don't fit the budget
   (ticket plus at least a cheap bite). Each drop is recorded with its reason.
3. Score what's left: stash items first, then place match, then price.
4. Build two or three itineraries around different events: the best match
   (a stash item when one fits), the cheapest, and one more. Each has dinner
   (the Project 1 agent as a tool), the event, the transit trip between them
   (Google Routes, through Person B's stash/travel.py) and a total per person.
5. Label "Cheapest" from the full totals, once dinner is priced in.
6. Run the output guardrail on the result.
"""

import contextvars
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from find.dinner import CHEAP_EATS, dinner_stop, dinner_time
from find.guardrail import age_problem, enforce
from schemas import Constraints, Event, Itinerary, Stop
from stash import travel
from tracing import observe, score

MAX_PLANS = 3


def plan_night(events: list[Event], constraints: Constraints,
               stash_ids: set[str] | None = None) -> list[Itinerary]:
    """Build two or three alternative itineraries from the given events."""
    plans, removed = plan_with_removed(events, constraints, stash_ids)
    if plans:
        plans[0].removed = removed
    return plans


@observe(name="plan_night")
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
        # Each thread gets a copy of the trace context, so dinner and travel calls nest under this span.
        built = list(pool_exec.map(
            lambda p: contextvars.copy_context().run(_itinerary, p[0], p[1], constraints, stash_ids),
            picks))
    plans = _label_cheapest([p for p in built if p is not None])

    plans, guard_removed = enforce(plans, constraints, pool)
    score("guardrail_blocked", float(len(guard_removed)),
          "; ".join(guard_removed) or "nothing blocked")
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
        if c.budget_per_person == 0:
            # "Free": only events that say they're free, and no paid dinner.
            if cost != 0:
                removed.append(f"{e.title}: " + ("price not stated" if cost is None else f"${cost:.0f}, not free"))
                continue
        elif c.budget_per_person is not None:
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
    event_stop = Stop(kind="event", title=e.title, start=e.start, cost_per_person=cost,
                      detail=_event_detail(e), event_id=e.id, from_stash=from_stash)
    if c.budget_per_person == 0:
        # A free night: the event on its own, since no paid dinner fits.
        return Itinerary(label=label, reason=_reason(e, label, 0.0, c, from_stash),
                         stops=[event_stop], total_per_person=0.0)
    # The cheapest plan keeps dinner at $; the others spend what the budget allows.
    dinner = dinner_stop(e.neighborhood, e.borough, left, when,
                         max_level=1 if label == "Cheapest" else 4)
    stops = [dinner, event_stop] if dinner.start and e.start and dinner.start < e.start \
        else [event_stop, dinner]
    total = round(sum(s.cost_per_person for s in stops), 2)
    trip = _travel(stops[0], stops[1], e)
    if trip:
        stops.insert(1, trip)
    return Itinerary(label=label, reason=_reason(e, label, total, c, from_stash),
                     stops=stops, total_per_person=total)


SUBWAY_FARE = 2.90


def _place(stop: Stop, e: Event) -> str:
    """Where a stop is, as an address Google Maps can route to."""
    area = ", ".join(p for p in (e.neighborhood, e.borough) if p) or "New York"
    if stop.kind == "event":
        return ", ".join(p for p in (e.address or e.venue, area, "New York, NY") if p)
    parts = stop.detail.split(" · ")
    if len(parts) > 1 and any(ch.isdigit() for ch in parts[1]):
        return parts[1]                                  # the dinner agent's street address
    return f"{stop.title}, {area}, New York, NY" if not stop.title.startswith(("Quick bite", "Dinner near")) \
        else f"{area}, New York, NY"


def _travel(first: Stop, second: Stop, e: Event) -> Stop | None:
    """The transit trip from the first stop to the second, arriving on time; None if Maps has none."""
    if e.source_name == "fixture" or not second.start:
        return None                                      # sample venues aren't real places
    origin, destination = _place(first, e), _place(second, e)
    if origin == destination:
        return None
    trip = travel._route(origin, destination, arrive=second.start)
    if not trip:
        return None
    minutes, lines = trip["minutes"], trip["lines"]
    if lines:
        title = f"{minutes} min by subway or bus ({', '.join(lines)})"
        detail = f"Leave by {travel._clock(second.start - timedelta(minutes=minutes))}. " \
                 f"${SUBWAY_FARE:.2f} fare each way, not counted in the total."
    else:
        title = f"{minutes} min walk"
        detail = f"Leave by {travel._clock(second.start - timedelta(minutes=minutes))}."
    return Stop(kind="travel", title=title, start=second.start - timedelta(minutes=minutes),
                detail=detail)


def _label_cheapest(plans: list[Itinerary]) -> list[Itinerary]:
    """Make sure the plan called "Cheapest" really costs the least, now that dinner is priced in."""
    cheap = next((p for p in plans if p.label == "Cheapest"), None)
    if cheap is None:
        return plans
    lowest = min(plans, key=lambda p: p.total_per_person)
    if lowest is not cheap and lowest.total_per_person < cheap.total_per_person:
        if lowest.label == "From your stash":
            cheap.label = "Another option" if not any(p.label == "Another option" for p in plans) \
                else "One more option"
            lowest.reason = lowest.reason.rstrip(".") + "; also the cheapest night that fits."
            return plans
        cheap.label, lowest.label = lowest.label, "Cheapest"
    lowest.reason = lowest.reason.rstrip(".") + "; the cheapest night that fits."
    return plans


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
    bits.append("free, bring snacks" if c.budget_per_person == 0 else f"${total:.0f} each with food")
    text = "; ".join(bits)
    return text[0].upper() + text[1:] + "."