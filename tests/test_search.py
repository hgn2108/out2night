"""Fan-out, normalizer and fallback tests, with recorded sample responses."""

import time
from datetime import datetime

from find import normalize, search, sources
from schemas import Constraints, Member

# Trimmed from the shapes the Ticketmaster Discovery API and Socrata return.
TM_EVENT = {
    "id": "G5vYZ123", "name": "Brooklyn Comedy Night", "url": "https://www.ticketmaster.com/event/G5vYZ123",
    "dates": {"start": {"localDate": "2026-12-11", "localTime": "20:00:00"}},
    "priceRanges": [{"type": "standard", "currency": "USD", "min": 18.0, "max": 25.0}],
    "classifications": [{"segment": {"name": "Arts & Theatre"}, "genre": {"name": "Comedy"},
                         "subGenre": {"name": "Comedy"}}],
    "pleaseNote": "This event is 21+. Valid ID required.",
    "_embedded": {"venues": [{"name": "Union Hall", "city": {"name": "Brooklyn"},
                              "address": {"line1": "702 Union St"}}]},
}
PARKS_EVENT = {
    "event_id": "12345", "title": "Winter Stargazing", "startdate": "2026-12-12T00:00:00.000",
    "starttime": "18:30", "location_description": "Great Lawn", "borough": "M",
    "cost_free": "1", "description": "Family friendly night under the stars.",
    "url": "https://www.nycgovparks.org/events/12345", "category": "Nature",
}
WEB_EVENT = {
    "title": "Late Show at The Bell House", "start": "2026-12-11T21:30:00", "venue": "The Bell House",
    "borough": "Brooklyn", "price_min": 20, "price_max": 20, "age_rule": "21_plus",
    "age_evidence_quote": "", "category": "Comedy", "url": "https://example.org/bell",
}


def test_ticketmaster_normalized():
    e = normalize.from_ticketmaster(TM_EVENT)
    assert e.id == "tm-G5vYZ123" and e.borough == "Brooklyn"
    assert (e.price_min, e.price_max) == (18.0, 25.0)
    assert e.age_rule == "21_plus" and "21+" in e.age_evidence_quote
    assert e.category == "comedy" and e.start == datetime(2026, 12, 11, 20, 0)


def test_ticketmaster_legal_age_flag():
    raw = {**TM_EVENT, "pleaseNote": "", "ageRestrictions": {"legalAgeEnforced": True}}
    assert normalize.from_ticketmaster(raw).age_rule == "21_plus"


def test_ticketmaster_without_age_words_is_not_stated():
    raw = {**TM_EVENT, "pleaseNote": "Doors at 7."}
    assert normalize.from_ticketmaster(raw).age_rule == "not_stated"


def test_open_data_normalized():
    e = normalize.from_open_data(PARKS_EVENT)
    assert e.borough == "Manhattan" and e.price_min == 0
    assert e.age_rule == "all_ages" and e.start == datetime(2026, 12, 12, 18, 30)
    assert e.source_url.startswith("https://www.nycgovparks.org")


def test_web_age_rule_without_quote_is_dropped_to_not_stated():
    assert normalize.from_grounding(WEB_EVENT).age_rule == "not_stated"


def test_records_without_title_or_date_are_dropped():
    assert normalize.from_ticketmaster({"name": "No date"}) is None
    assert normalize.from_open_data({"startdate": "2026-12-12"}) is None
    assert normalize.from_grounding({"title": "x", "start": "soon"}) is None


def test_parse_json_array_from_code_fence():
    text = 'Here you go:\n```json\n[{"title": "A"}, 3]\n```'
    assert sources.parse_json_array(text) == [{"title": "A"}]


def _use(monkeypatch, name, fetch):
    monkeypatch.setitem(search.SOURCES, name, (fetch, search.SOURCES[name][1]))


def test_fan_out_runs_in_parallel_and_merges(monkeypatch):
    def slow(raw):
        def fetch(q, k, c):
            time.sleep(0.3)
            return [raw]
        return fetch
    _use(monkeypatch, "ticketmaster", slow(TM_EVENT))
    _use(monkeypatch, "nyc_open_data", slow(PARKS_EVENT))
    _use(monkeypatch, "web_search", slow(WEB_EVENT))
    t = time.monotonic()
    events, status = search.search_with_status("anything this weekend")
    assert time.monotonic() - t < 0.8                 # parallel, not 0.9s in a row
    assert {e.source_name for e in events} >= {"ticketmaster", "nyc_open_data", "web_search"}
    assert all(s.startswith("ok") for s in status.values() if s != status.get("fixtures"))


def test_timeout_and_error_fall_back_to_fixtures(monkeypatch):
    monkeypatch.setattr(search, "SOURCE_TIMEOUT", 0.2)
    def hang(q, k, c):
        time.sleep(1)
        return []
    def boom(q, k, c):
        raise RuntimeError("down")
    _use(monkeypatch, "ticketmaster", hang)
    _use(monkeypatch, "nyc_open_data", boom)
    events, status = search.search_with_status("comedy")
    assert status["ticketmaster"].startswith("timeout")
    assert status["nyc_open_data"] == "error: RuntimeError"
    assert "only 0 live" in status["fixtures"]
    assert events and all(e.category == "comedy" for e in events)


def test_results_are_cached(monkeypatch):
    calls = []
    def fetch(q, k, c):
        calls.append(1)
        return [TM_EVENT]
    _use(monkeypatch, "ticketmaster", fetch)
    c = Constraints(members=[Member(age=21)])
    search.search_with_status("comedy", c)
    _, status = search.search_with_status("comedy", c)
    assert len(calls) == 1 and status["ticketmaster"].startswith("cached")


def test_same_event_from_two_sources_kept_once(monkeypatch):
    twin = {**WEB_EVENT, "title": "Brooklyn Comedy Night", "venue": "Union Hall",
            "start": "2026-12-11T20:00:00"}
    _use(monkeypatch, "ticketmaster", lambda q, k, c: [TM_EVENT])
    _use(monkeypatch, "web_search", lambda q, k, c: [twin])
    events, _ = search.search_with_status("comedy")
    assert sum(e.title == "Brooklyn Comedy Night" for e in events) == 1