"""Dinner stop: the Project 1 food agent, called as a tool. Owner: Person A.

The planner asks for one dinner spot near the event at a price level the
group's leftover budget allows. The Project 1 agent (agent.run_turn) picks the
place with its own tools; we read the structured restaurant result out of its
tool calls rather than parsing its reply text.

Prices come from Project 1's estimate_total_cost (tax and tip included). If
the agent fails or finds nothing, the stop is still returned with the estimate
and "pick a spot nearby", so a missing Maps key never breaks planning.
"""

import uuid
from datetime import datetime, timedelta
from functools import lru_cache

from schemas import Stop
from tools import estimate_total_cost

CHEAP_EATS = 8.0          # a slice or a food cart, when sit-down won't fit the budget
DEFAULT_LEVEL = 2         # no budget given


def per_person_cost(level: int) -> float:
    return estimate_total_cost(level, 1)["total"]


def pick_level(budget_left: float | None, max_level: int = 4) -> int | None:
    """Highest price level up to max_level that fits the money left, or None if none fits."""
    if budget_left is None:
        return min(DEFAULT_LEVEL, max_level)
    fitting = [lvl for lvl in range(1, max_level + 1) if per_person_cost(lvl) <= budget_left]
    return max(fitting) if fitting else None


def dinner_stop(near: str, borough: str, budget_left: float | None,
                when: datetime | None, max_level: int = 4) -> Stop | None:
    """A dinner stop that fits budget_left, or None if not even a cheap bite fits."""
    level = pick_level(budget_left, max_level)
    if level is None:
        if budget_left is not None and budget_left >= CHEAP_EATS:
            return Stop(kind="dinner", title=f"Quick bite near {near or borough}",
                        start=when, cost_per_person=CHEAP_EATS,
                        detail="A slice or a food cart (estimate). Sit-down won't fit the budget.")
        return None

    place = find_place(near, borough, level)
    cost = per_person_cost(level)
    if place:
        detail = f"{place.get('price') or '$' * level} · {place.get('address') or ''}"
        if place.get("rating"):
            detail += f" · rated {place['rating']}"
        if place.get("maps_url"):
            detail += f" · {place['maps_url']}"
        title = place.get("name") or f"Dinner near {near or borough}"
    else:
        title = f"Dinner near {near or borough}"
        detail = f"Pick a {'$' * level} spot nearby. Estimate includes tax and tip."
    return Stop(kind="dinner", title=title, start=when, cost_per_person=cost, detail=detail)


@lru_cache(maxsize=128)
def find_place(near: str, borough: str, level: int) -> dict | None:
    """Ask the Project 1 agent for one restaurant; None if it can't find one."""
    if not borough:
        return None
    from agent import _sessions, run_turn   # imported late: agent creates a Gemini client

    session = f"dinner-{uuid.uuid4().hex[:8]}"
    message = (f"Just pick one dinner spot for me near {near or borough}, {borough}. "
               f"Any cuisine, max price level {level}. Don't ask questions.")
    try:
        _, calls = run_turn(session, message)
    except Exception:
        return None
    finally:
        _sessions.pop(session, None)
    for call in calls:
        result = call.get("result") or {}
        if result.get("pick"):
            return result["pick"]
        if result.get("results"):
            return result["results"][0]
    return None


def dinner_time(event_start: datetime | None) -> datetime | None:
    """Dinner two hours before an event at 7pm or later, otherwise after it (6pm at the earliest)."""
    if event_start is None:
        return None
    if event_start.hour >= 19:
        return event_start - timedelta(hours=2)
    return max(event_start + timedelta(hours=2), event_start.replace(hour=18, minute=0))