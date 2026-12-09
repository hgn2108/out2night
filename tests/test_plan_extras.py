"""Plan labels, the trip between stops, and the critic's time limit."""

import time
from datetime import datetime

from find import dinner, planner, review
from find.planner import _label_cheapest, plan_with_removed
from schemas import Constraints, Event, Itinerary, Member, Stop, Verdict


def _plan(label, total):
    return Itinerary(label=label, reason="Fun night.", total_per_person=total,
                     stops=[Stop(kind="event", title=label, cost_per_person=total)])


def _event(i, price=15.0, hour=21):
    return Event(id=f"ev{i}", title=f"Show {i}", start=datetime(2026, 12, 12, hour), venue="Union Hall",
                 neighborhood="Park Slope", borough="Brooklyn", price_min=price, price_max=price,
                 age_rule="all_ages", source_name="web_search", source_url=f"https://example.org/{i}")


GROUP = Constraints(members=[Member(age=21), Member(age=22)], budget_per_person=40.0,
                    window_start=datetime(2026, 12, 12), window_end=datetime(2026, 12, 13, 4))


def test_cheapest_label_follows_the_full_total():
    plans = _label_cheapest([_plan("Best match", 27.26), _plan("Cheapest", 29.33)])
    assert [p.label for p in plans] == ["Cheapest", "Best match"]
    assert "cheapest" in plans[0].reason


def test_cheapest_label_kept_when_right():
    plans = _label_cheapest([_plan("Best match", 31.0), _plan("Cheapest", 22.0)])
    assert [p.label for p in plans] == ["Best match", "Cheapest"]


def test_stash_plan_keeps_its_label_when_cheapest():
    plans = _label_cheapest([_plan("From your stash", 18.0), _plan("Cheapest", 25.0),
                             _plan("Another option", 30.0)])
    assert [p.label for p in plans] == ["From your stash", "One more option", "Another option"]
    assert len({p.label for p in plans}) == 3          # labels stay unique


def test_trip_between_dinner_and_event(monkeypatch):
    monkeypatch.setattr(dinner, "find_place", lambda near, borough, level: None)
    calls = []
    def fake_route(origin, destination, arrive=None, depart=None):
        calls.append((origin, destination, arrive))
        return {"minutes": 12, "lines": ["F"]}
    monkeypatch.setattr(planner.travel, "_route", fake_route)
    plans, _ = plan_with_removed([_event(1)], GROUP, set())
    kinds = [s.kind for s in plans[0].stops]
    assert kinds == ["dinner", "travel", "event"]
    trip = plans[0].stops[1]
    assert trip.title == "12 min by subway or bus (F)" and "Leave by 8:48 PM" in trip.detail
    assert "Union Hall" in calls[0][1] and calls[0][2] == datetime(2026, 12, 12, 21)


def test_no_trip_stop_when_maps_has_no_route(monkeypatch):
    monkeypatch.setattr(dinner, "find_place", lambda near, borough, level: None)
    plans, _ = plan_with_removed([_event(1)], GROUP, set())
    assert [s.kind for s in plans[0].stops] == ["dinner", "event"]


def _plans_for(events):
    return [Itinerary(label=f"Plan {e.id}", reason="", total_per_person=20,
                      stops=[Stop(kind="event", title=e.title, event_id=e.id)]) for e in events]


def test_critic_checks_run_at_the_same_time(monkeypatch):
    def slow(e):
        time.sleep(0.4)
        return Verdict(event_id=e.id, status="confirmed")
    monkeypatch.setattr(review, "verify", slow)
    events = [_event(i) for i in range(3)]
    t = time.monotonic()
    kept, removed, conflict = review.review(_plans_for(events), events)
    assert time.monotonic() - t < 1.0                  # together, not 1.2s one after another
    assert len(kept) == 3 and not conflict


def test_slow_critic_doesnt_hold_up_the_answer(monkeypatch):
    monkeypatch.setattr(review, "CRITIC_BUDGET", 0.3)
    def stuck(e):
        time.sleep(2)
        return Verdict(event_id=e.id, status="conflict", diffs=["late"])
    monkeypatch.setattr(review, "verify", stuck)
    events = [_event(1)]
    t = time.monotonic()
    kept, removed, conflict = review.review(_plans_for(events), events)
    assert time.monotonic() - t < 1.0
    assert len(kept) == 1 and not removed and not conflict

def _price_change(listed):
    return lambda e: Verdict(event_id=e.id, status="conflict", price_min=listed,
                             diffs=[f"Price: you saved $15, the listing says ${listed:g}."])


def test_small_price_change_updates_the_plan(monkeypatch):
    monkeypatch.setattr(review, "verify", _price_change(19.26))
    events = [_event(1)]
    plans = [Itinerary(label="Best match", reason="", total_per_person=23.0,
                       stops=[Stop(kind="dinner", title="Slice", cost_per_person=8.0),
                              Stop(kind="event", title="Show 1", event_id="ev1", cost_per_person=15.0)])]
    kept, removed, conflict = review.review(plans, events, budget=30)
    assert len(kept) == 1 and not removed and conflict
    assert kept[0].total_per_person == 27.26 and kept[0].stops[1].cost_per_person == 19.26
    assert "official listing" in kept[0].stops[1].detail

 
def test_price_change_over_budget_removes_the_plan(monkeypatch):
    monkeypatch.setattr(review, "verify", _price_change(45))
    events = [_event(1)]
    plans = [Itinerary(label="Best match", reason="", total_per_person=23.0,
                       stops=[Stop(kind="event", title="Show 1", event_id="ev1", cost_per_person=15.0)])]
    kept, removed, _ = review.review(plans, events, budget=30)
    assert not kept and "over the $30 budget" in removed[0]


def test_date_change_removes_the_plan(monkeypatch):
    monkeypatch.setattr(review, "verify", lambda e: Verdict(
        event_id=e.id, status="conflict", diffs=["Date: you saved Sat Dec 12, the listing says Sun Dec 13."]))
    events = [_event(1)]
    kept, removed, conflict = review.review(_plans_for(events), events)
    assert not kept and conflict and "Dec 13" in removed[0]



def test_free_night_plans_free_events_without_dinner(monkeypatch):
    monkeypatch.setattr(dinner, "find_place", lambda near, borough, level: None)
    free = Constraints(members=[Member(age=19)] * 3, budget_per_person=0.0,
                       window_start=datetime(2026, 12, 12, 17), window_end=datetime(2026, 12, 13, 4))
    events = [_event(1, price=0.0, hour=19), _event(2, price=0.0, hour=20), _event(3, price=12.0, hour=20)]
    plans, removed = plan_with_removed(events, free, set())
    assert len(plans) == 2
    assert all(p.total_per_person == 0 and [s.kind for s in p.stops] == ["event"] for p in plans)
    assert any("Show 3: $12, not free" in r for r in removed)


def test_night_request_starts_in_the_evening(monkeypatch):
    from datetime import date
    from find import constraints
    def no_llm(message, today):
        raise RuntimeError("no LLM")
    monkeypatch.setattr(constraints, "_llm_parse", no_llm)
    c, _ = constraints.parse_constraints("something fun saturday night under $40 each", date(2026, 12, 9))
    assert c.window_start == datetime(2026, 12, 12, 17, 0)
    day, _ = constraints.parse_constraints("something fun saturday under $40 each", date(2026, 12, 9))
    assert day.window_start == datetime(2026, 12, 12, 0, 0)


def test_complete_fills_missing_price_and_review_reuses_the_check(monkeypatch):
    calls = []
    def listing(e):
        calls.append(e.id)
        return Verdict(event_id=e.id, status="confirmed", price_min=18.0, price_max=18.0)
    monkeypatch.setattr(review, "verify", listing)
    no_price = _event(1).model_copy(update={"price_min": None, "price_max": None})
    priced = _event(2)
    notes = review.complete([no_price, priced], GROUP)
    assert no_price.price_min == 18.0 and "price" in notes[0]
    assert calls == ["ev1"]                            # the priced event wasn't looked up
    review.review(_plans_for([no_price]), [no_price])
    assert calls == ["ev1"]                            # review reused the verdict


def test_complete_skips_events_outside_the_window(monkeypatch):
    calls = []
    monkeypatch.setattr(review, "verify", lambda e: calls.append(e.id))
    late = _event(1).model_copy(update={"price_min": None, "start": datetime(2026, 12, 20, 21)})
    assert review.complete([late], GROUP) == [] and calls == []
