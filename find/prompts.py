"""Dynamic instructions: the planner's system prompt is built fresh for every run. Owner: Person A.

It is assembled from three things that change per request:
- today's date and weekday, so "this Friday" and "tonight" mean the right day,
- the group's constraints (how many, the youngest age, the budget, where, when),
- the user's saved tastes, read from what they keep in their stash.

An under-21 group also gets a "never suggest" block, so the model's wording
never recommends a bar or a 21+ show even though the guardrail would catch it.
"""

from collections import Counter
from datetime import date

from schemas import Constraints, Event

BASE = """You write the short pitch for each night-out plan in an app for young adults in New York City.
Plans are already built and checked: never change a venue, time, price or stop, and never add one.
For each plan write one sentence (under 25 words) on why this group would pick it.
Be concrete and friendly. Mention a saved taste when a plan matches one."""


def tastes_from(stash: list[Event], limit: int = 4) -> list[str]:
    """The categories and vibe tags the user saves most often."""
    counts = Counter()
    for e in stash:
        if e.category:
            counts[e.category.lower()] += 2
        counts.update(t.lower() for t in e.vibe_tags)
    return [t for t, _ in counts.most_common(limit)]


def build_system_prompt(today: date, c: Constraints, tastes: list[str]) -> str:
    lines = [BASE, "", f"Today is {today:%A, %B %d, %Y}."]

    n = len(c.members)
    ages = sorted(m.age for m in c.members)
    if n > 1:
        lines.append(f"The group is {n} people, aged {', '.join(map(str, ages))}.")
    elif ages:
        lines.append(f"It's one person, aged {ages[0]}.")
    if c.budget_per_person is not None:
        lines.append(f"Budget: ${c.budget_per_person:.0f} per person, food included. "
                     "Say when a plan leaves money to spare.")
    if c.window_start:
        lines.append(f"They want to go out {c.window_start:%A %B %d}.")
    where = c.neighborhood or c.borough
    if where:
        lines.append(f"They asked for {where}.")
    if tastes:
        lines.append(f"From their stash they like: {', '.join(tastes)}.")

    youngest = c.youngest_age
    if youngest is not None and youngest < 21:
        lines += ["", f"Someone in this group is {youngest}. Never suggest drinks, bars, "
                      "or getting into anything 21+. Don't joke about fake IDs."]
    return "\n".join(lines)