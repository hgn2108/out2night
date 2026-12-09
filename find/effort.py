"""Dynamic reasoning effort: how hard Gemini should think, decided per request. Owner: Person A.

Low effort for lookups and clear one-person requests. High effort when the
plan has to satisfy several people at once (different ages, a shared budget)
or when the critic found that a listing disagrees with what we had.
"""

from dataclasses import dataclass

from schemas import Constraints

BUDGETS = {"low": 0, "high": 4096}     # Gemini 2.5 thinking budget in tokens


@dataclass
class Effort:
    level: str
    thinking_budget: int
    why: str


def pick_effort(route: str, c: Constraints, critic_conflict: bool = False) -> Effort:
    if critic_conflict:
        return Effort("high", BUDGETS["high"], "the critic found a listing that disagrees")
    ages = {m.age for m in c.members}
    if len(c.members) > 1 and (len(ages) > 1 or c.budget_per_person is not None):
        return Effort("high", BUDGETS["high"],
                      f"{len(c.members)} people with different ages or a shared budget")
    if route == "search":
        return Effort("low", BUDGETS["low"], "a lookup")
    return Effort("low", BUDGETS["low"], "one person, clear request")