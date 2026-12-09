from datetime import datetime

import pytest

from schemas import Event
from stash import dedupe


@pytest.fixture(autouse=True)
def no_maps(monkeypatch):
    monkeypatch.setattr(dedupe, "_place", lambda q: None)


def ev(title, start, venue="", address="", **kw):
    return Event(id=title[:6] + venue[:3], title=title, start=datetime.fromisoformat(start),
                 venue=venue, address=address, **kw)


def test_same_party_from_two_posts():
    a = ev("Young Money Night", "2026-12-18T23:00", "SOB's", "204 Varick St")
    b = ev("YOUNG MONEY NIGHT NYC", "2026-12-18T23:00", "S.O.B.'s")
    assert dedupe.same_event(a, b)


def test_street_address_matches_different_venue_names():
    a = ev("Back That Sleigh Up", "2026-12-17T21:00", "Sounds of Brazil", "204 Varick St")
    b = ev("Back That Sleigh Up!", "2026-12-17T21:00", "", "204 Varick St, New York, NY")
    assert dedupe.same_event(a, b)


def test_different_day_or_show_is_not_a_duplicate():
    a = ev("Laufey Jazz Night", "2026-12-07T19:00", "929 Jazz Club")
    assert not dedupe.same_event(a, ev("Laufey Jazz Night", "2026-12-14T19:00", "929 Jazz Club"))
    assert not dedupe.same_event(a, ev("Winter K-Pop Jazz Night", "2026-12-07T19:00", "929 Jazz Club"))


def test_merge_fills_gaps_and_notes_disagreement():
    saved = ev("Young Money Night", "2026-12-18T23:00", "SOB's")
    new = ev("Young Money Night", "2026-12-18T23:00", "SOB's", "204 Varick St",
             price_min=20, price_max=20, age_rule="21_plus", source_name="membersonlyrsvp")
    note = dedupe.merge(saved, new)
    assert saved.price_min == 20 and saved.age_rule == "21_plus" and saved.address == "204 Varick St"
    assert "membersonlyrsvp" in note and "disagree" not in note

    other = ev("Young Money Night", "2026-12-18T23:00", "SOB's", price_min=35, age_rule="18_plus")
    note = dedupe.merge(saved, other)
    assert "$35" in note and "18+" in note and saved.price_min == 20
