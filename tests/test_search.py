"""Fan-out, normalizer and fallback tests, with recorded sample responses."""

import time
from datetime import datetime
import requests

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
# Real row shape from fudw-fgrp (the Parks listing, which stopped updating in 2021).
PARKS_EVENT = {
    "event_id": "173635", "title": "Central Park Tour: Iconic Views of Central Park",
    "date": "2018-10-21T00:00:00.000", "start_time": "11:00", "end_time": "12:30",
    "location_description": "Mid-park between 64th and 65th Streets.",
    "description": "<p>Take our signature tour&nbsp;of the park. All ages welcome.</p>",
    "cost_free": "0", "cost_description": "Tickets: $15 per person.",
    "url": "central-park-tour-iconic-views-of-central-park",
}
# Row shape from tvpp-9vvx (NYC Permitted Event Information), the default.
PERMIT_EVENT = {
    "event_id": "812345", "event_name": "BEDFORD AVENUE HOLIDAY STREET FAIR",
    "start_date_time": "2026-12-12T11:00:00.000", "end_date_time": "2026-12-12T18:00:00.000",
    "event_agency": "Street Activity Permit Office", "event_type": "Street Event",
    "event_borough": "Brooklyn", "event_location": "BEDFORD AVENUE between N 7 ST and N 4 ST",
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


def test_parks_listing_normalized():
    e = normalize.from_open_data(PARKS_EVENT)
    assert e.start == datetime(2018, 10, 21, 11, 0)
    assert e.price_min is None and "$15" in e.price_note
    assert e.age_rule == "all_ages" and "<p>" not in e.age_evidence_quote
    assert e.source_url == ("https://www.nycgovparks.org/events/2018/10/21/"
                            "central-park-tour-iconic-views-of-central-park")


def test_permitted_event_normalized():
    e = normalize.from_open_data({**PERMIT_EVENT, "_dataset": "tvpp-9vvx"})
    assert e.title == "Bedford Avenue Holiday Street Fair"
    assert e.borough == "Brooklyn" and e.price_min == 0
    assert e.age_rule == "all_ages" and "Public street event" in e.age_evidence_quote
    assert e.start == datetime(2026, 12, 12, 11, 0)
    assert e.source_url.endswith("tvpp-9vvx.json?event_id=812345")


def test_other_permitted_events_keep_age_not_stated():
    e = normalize.from_open_data({**PERMIT_EVENT, "event_type": "Special Event"})
    assert e.age_rule == "not_stated"


def test_permitted_sports_and_shoots_are_dropped():
    for kind in ("Sport - Youth", "Production Event", "Construction"):
        assert normalize.from_open_data({**PERMIT_EVENT, "event_type": kind}) is None

def test_closures_and_displays_are_dropped():
    for name in ("Farragut Lawn Closure", "Chanukah Menorah", "Lawn maintenance", "Stage Setup",
                 "Catholic League Creche Display 2026"):
        assert normalize.from_open_data({**PERMIT_EVENT, "event_name": name}) is None


def test_small_hours_permits_are_dropped():
    def permit(start, end):
        return {**PERMIT_EVENT, "start_date_time": f"2026-12-12T{start}:00.000",
                "end_date_time": f"2026-12-12T{end}:00.000" if end else ""}
    assert normalize.from_open_data(permit("00:00", "23:59")) is None
    assert normalize.from_open_data(permit("00:01", "23:59")) is None
    assert normalize.from_open_data(permit("05:00", "17:00")) is None
    assert normalize.from_open_data(permit("00:00", None)) is None


def test_late_night_permit_with_a_real_end_is_kept():
    short = {**PERMIT_EVENT, "start_date_time": "2026-12-12T00:00:00.000",
             "end_date_time": "2026-12-12T03:00:00.000"}
    assert normalize.from_open_data(short) is not None


def test_grounding_redirect_is_followed(monkeypatch):
    real = "https://www.merchantshouse.org/christmas-carol"
    class Head:
        headers = {"Location": real}
    monkeypatch.setattr(sources.requests, "head", lambda url, **kw: Head())
    redirect = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQG"
    assert sources.resolve_redirect(redirect) == real
    assert sources.resolve_redirect(real) == real


def test_web_age_rule_without_quote_is_dropped_to_not_stated():
    assert normalize.from_grounding(WEB_EVENT).age_rule == "not_stated"


def test_records_without_title_or_date_are_dropped():
    assert normalize.from_ticketmaster({"name": "No date"}) is None
    assert normalize.from_open_data({"date": "2026-12-12"}) is None
    assert normalize.from_grounding({"title": "x", "start": "soon"}) is None


def test_parse_json_array_from_code_fence():
    text = 'Here you go:\n```json\n[{"title": "A"}, 3]\n```'
    assert sources.parse_json_array(text) == [{"title": "A"}]

class FakeResponse:
    def __init__(self, status, payload=None, text=""):
        self.status_code, self._payload, self.text = status, payload, text

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}", response=self)


def test_open_data_finds_the_date_column_after_a_400(monkeypatch):
    calls = []
    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(params)
        if params == {"$limit": 1}:
            return FakeResponse(200, [{"event_name": "x", "startdate": "2026-12-12T10:00:00.000"}])
        if "start_date_time" in params.get("$where", ""):
            return FakeResponse(400, text="No such column: start_date_time")
        return FakeResponse(200, [PERMIT_EVENT])
    monkeypatch.setattr(sources.requests, "get", fake_get)
    rows = sources.fetch_open_data("", "", None)
    assert rows and rows[0]["_dataset"] == "tvpp-9vvx"
    assert "startdate" in calls[-1]["$where"]
def test_web_search_runs_three_wordings_and_merges(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    seen = []
    def fake_ground(query, start, end):
        seen.append(query)
        if "cheap" in query:
            raise RuntimeError("one wording failed")
        return [{"title": query, "url": "https://example.org/x"}]
    monkeypatch.setattr(sources, "_ground", fake_ground)
    c = Constraints(members=[Member(age=21)], budget_per_person=30, borough="Brooklyn",
                    window_start=datetime(2030, 12, 13), window_end=datetime(2030, 12, 14, 4))
    items = sources.fetch_web_search("21+ comedy in Brooklyn under $30 this Friday", "comedy", c)
    assert len(seen) == 3 and seen[0].startswith("21+ comedy")
    assert any("comedy events in Brooklyn, New York City" in q for q in seen)
    assert len(items) == 2                             # the failed wording is skipped


def test_web_search_reports_error_when_every_wording_fails(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    def boom(query, start, end):
        raise RuntimeError("down")
    monkeypatch.setattr(sources, "_ground", boom)
    try:
        sources.fetch_web_search("comedy", "comedy", None)
        raise AssertionError("expected an error")
    except RuntimeError as e:
        assert str(e) == "down"


def test_error_status_shows_the_api_message():
    e = requests.HTTPError("400", response=FakeResponse(400, text="No such column: start_date_time"))
    assert search.describe_error(e) == "HTTP 400: No such column: start_date_time"


def _use(monkeypatch, name, fetch):
    monkeypatch.setitem(search.SOURCES, name, (fetch, search.SOURCES[name][1]))


def test_fan_out_runs_in_parallel_and_merges(monkeypatch):
    def slow(raw):
        def fetch(q, k, c):
            time.sleep(0.3)
            return [raw]
        return fetch
    _use(monkeypatch, "ticketmaster", slow(TM_EVENT))
    _use(monkeypatch, "nyc_open_data", slow(PERMIT_EVENT))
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
    assert status["nyc_open_data"] == "error: RuntimeError: down"
    assert "no live source answered" in status["fixtures"]
    assert events and all(e.category == "comedy" for e in events)

def test_no_sample_events_when_a_live_source_answered(monkeypatch):
    _use(monkeypatch, "web_search", lambda q, k, c: [WEB_EVENT])
    events, status = search.search_with_status("comedy")
    assert "fixtures" not in status
    assert [e.source_name for e in events] == ["web_search"]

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