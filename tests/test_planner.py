"""Planner and guardrail tests, offline: Gemini and the dinner agent are stubbed."""

import json
from datetime import date, datetime
from pathlib import Path

import pytest

from find import constraints as constraints_mod
from find import dinner
from find.guardrail import enforce
from find.planner import plan_with_removed
from schemas import Constraints, Event, Itinerary, Member, Stop

ROOT = Path(__file__).parent.parent
EVENTS = [Event(**e) for e in json.loads((ROOT / "fixtures/events.json").read_text())]
STASH = [Event(**e) for e in json.loads((ROOT / "fixtures/stash.json").read_text())]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(dinner, "find_place", lambda near, borough, level: None)
    def no_llm(message, today):
        raise RuntimeError("no LLM")
    monkeypatch.setattr(constraints_mod, "_llm_parse", no_llm)


def saturday_group(budget=40.0, ages=(20, 21, 21, 21)):
    return Constraints(members=[Member(age=a) for a in ages], budget_per_person=budget,
                       window_start=datetime(2026, 12, 12), window_end=datetime(2026, 12, 13, 4))


def test_group_plans_are_safe_and_in_budget():
    c = saturday_group()
    plans, removed = plan_with_removed(STASH + EVENTS, c, {e.id for e in STASH})
    assert len(plans) >= 2
    by_id = {e.id: e for e in STASH + EVENTS}
    for p in plans:
        assert p.total_per_person <= 40
        for s in p.stops:
            if s.kind == "event":
                assert by_id[s.event_id].age_rule in ("all_ages", "18_plus")
    assert any("Warehouse Rave" in r and "21+" in r for r in removed)
    assert any("Jazz Trio" in r and "not stated" in r for r in removed)


def test_stash_item_comes_first():
    c = saturday_group()
    plans, _ = plan_with_removed(STASH + EVENTS, c, {e.id for e in STASH})
    assert plans[0].label == "From your stash"
    assert any(s.from_stash for s in plans[0].stops)


def test_every_plan_has_event_and_dinner():
    plans, _ = plan_with_removed(EVENTS, saturday_group(), set())
    for p in plans:
        assert {s.kind for s in p.stops} == {"event", "dinner"}
        assert p.reason


def test_no_plan_when_nothing_fits():
    plans, removed = plan_with_removed(EVENTS, saturday_group(budget=5), set())
    assert plans == []
    assert removed


def test_guardrail_blocks_21_plus_for_under_21():
    rave = next(e for e in STASH if "Warehouse Rave" in e.title)
    bad = Itinerary(label="Bad", reason="x", total_per_person=30, stops=[
        Stop(kind="event", title=rave.title, event_id=rave.id, cost_per_person=30)])
    kept, removed = enforce([bad], saturday_group(), [rave])
    assert kept == [] and "21+" in removed[0]


def test_guardrail_blocks_over_budget():
    market = next(e for e in EVENTS if "Night Market" in e.title)
    bad = Itinerary(label="Pricey", reason="x", total_per_person=41, stops=[
        Stop(kind="event", title=market.title, event_id=market.id)])
    kept, removed = enforce([bad], saturday_group(), [market])
    assert kept == [] and "over the $40 budget" in removed[0]


def test_guardrail_blocks_missing_source():
    e = EVENTS[0].model_copy(update={"source_url": ""})
    it = Itinerary(label="X", reason="x", total_per_person=20, stops=[
        Stop(kind="event", title=e.title, event_id=e.id)])
    kept, _ = enforce([it], Constraints(members=[Member(age=25)]), [e])
    assert kept == []


def test_dinner_level_fits_leftover():
    assert dinner.pick_level(40) == 2      # $38.66 with tax and tip
    assert dinner.pick_level(20) == 1      # $19.33
    assert dinner.pick_level(10) is None   # cheap eats only
    assert dinner.pick_level(None) == 2


# The two "Done when" prompts, through the same code path as /chat.

def test_done_21_plus_comedy_brooklyn(monkeypatch):
    import app
    monkeypatch.setattr(app, "parse_constraints",
                        lambda m: constraints_mod.parse_constraints(m, date(2026, 12, 9)))
    _, data = app.handle(app.Route.SEARCH, "21+ comedy in Brooklyn under $30 this Friday", "grader")
    plans = data["itineraries"]
    assert len(plans) >= 2
    for p in plans:
        assert p["total_per_person"] <= 30
        event = next(s for s in p["stops"] if s["kind"] == "event")
        assert "https://" in event["detail"]          # source link shown


def test_done_group_of_four(monkeypatch):
    import app
    monkeypatch.setattr(app, "parse_constraints",
                        lambda m: constraints_mod.parse_constraints(m, date(2026, 12, 9)))
    # The fixture stash, not the seeded real posts, so the test doesn't move when those change.
    monkeypatch.setattr(app.store, "list_stash", lambda user: list(STASH))
    reply, data = app.handle(app.Route.PLAN, "4 of us, one is 20, $40 each, Saturday", "grader")
    plans = data["itineraries"]
    assert len(plans) >= 2
    assert any(s["from_stash"] for p in plans for s in p["stops"])
    assert all(p["total_per_person"] <= 40 for p in plans)
    assert "Removed:" in reply