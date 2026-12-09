"""Dynamic instructions, dynamic reasoning effort, the plan writer and the critic check."""

import json
from datetime import date, datetime
from pathlib import Path

from find import review as review_mod
from find import writer
from find.effort import pick_effort
from find.prompts import build_system_prompt, tastes_from
from find.review import review
from schemas import Constraints, Event, Itinerary, Member, Stop, Verdict

ROOT = Path(__file__).parent.parent
STASH = [Event(**e) for e in json.loads((ROOT / "fixtures/stash.json").read_text())]

GROUP = Constraints(members=[Member(age=a) for a in (20, 21, 21, 21)], budget_per_person=40,
                    window_start=datetime(2026, 12, 12), borough="Brooklyn")
SOLO = Constraints(members=[Member(age=25)])


def plan(label="Cheapest", event_id="fx-s2", reason="template"):
    return Itinerary(label=label, reason=reason, total_per_person=30, stops=[
        Stop(kind="dinner", title="Dinner", cost_per_person=15),
        Stop(kind="event", title="Show", event_id=event_id, cost_per_person=15)])


def test_prompt_changes_with_date_group_and_tastes():
    p = build_system_prompt(date(2026, 12, 9), GROUP, ["music", "jazz"])
    assert "Wednesday, December 09, 2026" in p
    assert "4 people, aged 20, 21, 21, 21" in p
    assert "$40 per person" in p and "Brooklyn" in p
    assert "music, jazz" in p
    assert "Never suggest drinks" in p          # under-21 block
    solo = build_system_prompt(date(2026, 12, 10), SOLO, [])
    assert "Never suggest drinks" not in solo and "one person, aged 25" in solo
    assert solo != p


def test_tastes_come_from_the_stash():
    tastes = tastes_from(STASH)
    assert tastes and "music" in tastes


def test_effort_low_for_lookup_high_for_group_or_conflict():
    assert pick_effort("search", SOLO).level == "low"
    assert pick_effort("plan", SOLO).level == "low"
    high = pick_effort("plan", GROUP)
    assert high.level == "high" and high.thinking_budget > 0
    assert pick_effort("search", SOLO, critic_conflict=True).level == "high"


def test_writer_only_changes_reasons(monkeypatch):
    monkeypatch.setattr(writer, "_llm_pitches", lambda plans, prompt, budget: [
        writer.Pitch(label="Cheapest", reason="Free fun, all ages."),
        writer.Pitch(label="Made up", reason="ignored")])
    out = writer.write_reasons([plan()], "prompt", 0)
    assert out[0].reason == "Free fun, all ages."
    assert out[0].total_per_person == 30 and len(out[0].stops) == 2


def test_writer_keeps_template_when_llm_fails():
    assert writer.write_reasons([plan()], "prompt", 0)[0].reason == "template"


def test_critic_conflict_removes_plan(monkeypatch):
    def fake_verify(e):
        status = "conflict" if e.id == "fx-t1" else "confirmed"
        return Verdict(event_id=e.id, status=status, diffs=["price: $20 vs $35"])
    monkeypatch.setattr(review_mod, "verify", fake_verify)
    kept, removed, conflict = review([plan("A", "fx-t1"), plan("B", "fx-t2")], STASH)
    assert [p.label for p in kept] == ["B"]
    assert conflict and "$35" in removed[0]


def test_unverified_does_not_remove():
    kept, removed, conflict = review([plan("A", "fx-t1")], STASH)
    assert len(kept) == 1 and not removed and not conflict