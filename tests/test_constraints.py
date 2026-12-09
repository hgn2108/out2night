"""Constraint parser tests. Offline by default; set GEMINI_API_KEY to also test Gemini."""

import os
from datetime import date, datetime

import pytest

from find import constraints
from find.constraints import build, parse_constraints, regex_parse

TODAY = date(2026, 12, 9)  # a Wednesday


def offline(monkeypatch):
    def boom(message, today):
        raise RuntimeError("no LLM")
    monkeypatch.setattr(constraints, "_llm_parse", boom)


def test_group_with_one_under_21(monkeypatch):
    offline(monkeypatch)
    c, notes = parse_constraints("4 of us, one is 20, $40 each, Saturday", TODAY)
    assert len(c.members) == 4
    assert c.youngest_age == 20
    assert sorted(m.age for m in c.members) == [20, 21, 21, 21]
    assert c.budget_per_person == 40
    assert c.window_start == datetime(2026, 12, 12, 0, 0)
    assert c.window_end == datetime(2026, 12, 13, 4, 0)
    assert any("3 of 4" in n for n in notes)


def test_solo_21_plus_comedy(monkeypatch):
    offline(monkeypatch)
    c, _ = parse_constraints("21+ comedy in Brooklyn under $30 this Friday", TODAY)
    assert c.youngest_age == 21
    assert c.budget_per_person == 30
    assert c.borough == "Brooklyn"
    assert c.window_start == datetime(2026, 12, 11, 0, 0)


def test_neighborhood_sets_borough(monkeypatch):
    offline(monkeypatch)
    c, _ = parse_constraints("something fun in Williamsburg tonight", TODAY)
    assert c.neighborhood == "Williamsburg"
    assert c.borough == "Brooklyn"
    assert c.window_start == datetime(2026, 12, 9, 17, 0)      # "tonight" starts in the evening


def test_no_age_no_date_is_cautious(monkeypatch):
    offline(monkeypatch)
    c, notes = parse_constraints("jazz somewhere", TODAY)
    assert c.youngest_age == 18          # never assume 21+ unless asked
    assert c.budget_per_person is None
    assert c.window_end == datetime(2026, 12, 17, 4, 0)
    assert len(notes) == 2


def test_weekend_spans_friday_to_sunday():
    p = regex_parse("three of us this weekend", TODAY)
    assert p.group_size == 3
    assert (p.start_date, p.end_date) == ("2026-12-11", "2026-12-13")


def test_bad_llm_dates_are_ignored():
    from find.constraints import Parsed
    c, _ = build(Parsed(start_date="not a date"), TODAY)
    assert c.window_start == datetime(2026, 12, 9, 0, 0)


@pytest.mark.skipif(not os.environ.get("GEMINI_API_KEY"), reason="needs GEMINI_API_KEY")
def test_llm_group_request():
    c, _ = parse_constraints("4 of us, one is 20, $40 each, Saturday", TODAY)
    assert c.youngest_age == 20 and len(c.members) == 4
    assert c.budget_per_person == 40
    assert c.window_start == datetime(2026, 12, 12, 0, 0)


@pytest.mark.skipif(not os.environ.get("GEMINI_API_KEY"), reason="needs GEMINI_API_KEY")
def test_llm_solo_request():
    c, _ = parse_constraints("21+ comedy in Brooklyn under $30 this Friday", TODAY)
    assert c.youngest_age == 21 and c.budget_per_person == 30
    assert c.borough == "Brooklyn"
    assert c.window_start == datetime(2026, 12, 11, 0, 0)