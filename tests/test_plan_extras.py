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


def test_critic_conflict_removes_the_plan(monkeypatch):
    monkeypatch.setattr(review, "verify", lambda e: Verdict(
        event_id=e.id, status="conflict", diffs=["Price: you saved $15, the listing says $45."]))
    events = [_event(1)]
    kept, removed, conflict = review.review(_plans_for(events), events)
    assert not kept and conflict and "$45" in removed[0]
