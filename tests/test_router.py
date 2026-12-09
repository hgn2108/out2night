"""Router tests. Offline by default; set GEMINI_API_KEY to also test the LLM path."""

import os

import pytest

from find import router
from find.router import Route, keyword_route, route

CASES = [
    ("21+ comedy in Brooklyn under $30 this Friday", Route.SEARCH),
    ("anything free tonight?", Route.SEARCH),
    ("jazz in Harlem this weekend", Route.SEARCH),
    ("4 of us, one is 20, $40 each, Saturday", Route.PLAN),
    ("plan my Friday night in Bushwick", Route.PLAN),
    ("three of us want dinner and a show, $50 per person", Route.PLAN),
    ("what's in my stash?", Route.STASH_QUESTION),
    ("which of my saved events are this weekend?", Route.STASH_QUESTION),
    ("save this: Jazz Night, Fri 8pm, $20 at The Loft", Route.STASH_INTAKE),
    ("https://www.instagram.com/p/abc123/", Route.STASH_INTAKE),
    ("check this out https://dice.fm/event/xyz", Route.STASH_INTAKE),
    ("add Warehouse Rave Sat 11pm Bushwick $30 21+", Route.STASH_INTAKE),
]


@pytest.mark.parametrize("message,expected", CASES)
def test_keyword_route(message, expected):
    assert keyword_route(message) == expected


def test_attachment_skips_llm(monkeypatch):
    monkeypatch.setattr(router, "_llm_route", lambda m: pytest.fail("LLM was called"))
    assert route("look at this flyer", has_attachment=True) == Route.STASH_INTAKE


def test_llm_failure_falls_back(monkeypatch):
    def boom(message):
        raise RuntimeError("quota")
    monkeypatch.setattr(router, "_llm_route", boom)
    assert route("4 of us, one is 20, $40 each, Saturday") == Route.PLAN


@pytest.mark.skipif(not os.environ.get("GEMINI_API_KEY"), reason="needs GEMINI_API_KEY")
@pytest.mark.parametrize("message,expected", CASES)
def test_llm_route(message, expected):
    assert route(message) == expected