"""Shared test setup: no test reaches a live event source or pays for a Gemini call it doesn't test."""

from datetime import datetime

import pytest

from find import planner, review, search, sources, writer
from schemas import Verdict


def _skipped(query, keyword, c):
    raise sources.SourceSkipped("disabled in tests")


def _no_llm(*args, **kwargs):
    raise RuntimeError("LLM disabled in tests")


@pytest.fixture(autouse=True)
def no_live_sources(monkeypatch):
    for name, (_, to_event) in list(search.SOURCES.items()):
        monkeypatch.setitem(search.SOURCES, name, (_skipped, to_event))
    monkeypatch.setattr(writer, "_llm_pitches", _no_llm)
    monkeypatch.setattr(review, "verify",
                        lambda e: Verdict(event_id=e.id, status="unverified", checked_at=datetime.now()))
    monkeypatch.setattr(planner.travel, "_route", lambda *a, **k: None)
    search._cache.clear()
    yield
    search._cache.clear()