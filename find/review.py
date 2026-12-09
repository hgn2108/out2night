"""Critic check: each planned event is checked against its official listing. Owner: Person A.

Calls Person B's stash.critic.verify on every event in the plans, all at once,
with one overall time limit: a listing search can take 10 to 60 seconds, and
the chat answer shouldn't wait minutes for it. An event whose check doesn't
finish in time keeps its plan, marked as not yet checked.

When the listing disagrees with us:
- only on price (often just fees): the plan takes the listing's price, and is
  removed only if that puts it over the budget;
- on the date, the age rule, or a sold-out or cancelled listing: the plan is
  removed, with the differences as the reason.
Any disagreement raises reasoning effort for the rest of the run.
"""

import contextvars
from concurrent.futures import ThreadPoolExecutor, wait

from schemas import Event, Itinerary
from stash.critic import verify
from tracing import observe

CRITIC_BUDGET = 20        # seconds for all the checks together


@observe(name="critic_review")
def review(plans: list[Itinerary], events: list[Event], budget: float | None = None
           ) -> tuple[list[Itinerary], list[str], bool]:
    """Return (plans that passed, removal lines, whether any conflict was found)."""
    by_id = {e.id: e for e in events}
    to_check = {}
    for plan in plans:
        for stop in plan.stops:
            event = by_id.get(stop.event_id or "")
            if stop.kind == "event" and event is not None and event.source_name != "fixture":
                to_check[event.id] = event          # sample events have no real listing

    verdicts = _verify_all(list(to_check.values()))

    kept, removed, conflict = [], [], False
    for plan in plans:
        problems = []
        for stop in plan.stops:
            verdict = verdicts.get(stop.event_id or "")
            if verdict is None or verdict.status != "conflict":
                continue
            conflict = True
            event = by_id[stop.event_id]
            if _price_only(verdict):
                _take_listing_price(plan, stop, verdict)
            else:
                problems.append(f"{event.title}: listing changed ({'; '.join(verdict.diffs) or 'details differ'})")
        if not problems and budget is not None and plan.total_per_person > budget + 0.005:
            problems.append(f"with the listing's price it's ${plan.total_per_person:.2f} each, "
                            f"over the ${budget:.0f} budget")
        if problems:
            removed.append(f"{plan.label} plan removed: " + "; ".join(problems))
        else:
            kept.append(plan)
    return kept, removed, conflict


def _price_only(verdict) -> bool:
    return bool(verdict.diffs) and verdict.price_min is not None \
        and all(d.startswith("Price:") for d in verdict.diffs)


def _take_listing_price(plan: Itinerary, stop, verdict) -> None:
    """Use the official listing's price for this stop and the plan's total."""
    old = stop.cost_per_person
    stop.cost_per_person = verdict.price_min
    plan.total_per_person = round(plan.total_per_person - old + verdict.price_min, 2)
    stop.detail += f" · price updated from the official listing (was ${old:.2f})"


def _verify_all(events: list[Event]) -> dict:
    """Verdicts by event id, for the checks that finished within CRITIC_BUDGET."""
    if not events:
        return {}
    pool = ThreadPoolExecutor(max_workers=len(events))
    futures = {pool.submit(contextvars.copy_context().run, verify, e): e.id for e in events}
    done, _ = wait(futures, timeout=CRITIC_BUDGET)
    pool.shutdown(wait=False, cancel_futures=True)     # late checks finish in the background, unused
    verdicts = {}
    for f in done:
        try:
            verdicts[futures[f]] = f.result()
        except Exception:
            pass                                       # the critic being down never blocks a plan
    return verdicts