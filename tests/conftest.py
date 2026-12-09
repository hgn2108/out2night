"""Shared test setup: no test reaches a live event source or pays for a Gemini call it doesn't test."""

import pytest

from find import search, sources, writer


def _skipped(query, keyword, c):
    raise sources.SourceSkipped("disabled in tests")


def _no_llm(*args, **kwargs):
    raise RuntimeError("LLM disabled in tests")


@pytest.fixture(autouse=True)
def no_live_sources(monkeypatch):
    for name, (_, to_event) in list(search.SOURCES.items()):
        monkeypatch.setitem(search.SOURCES, name, (_skipped, to_event))
    monkeypatch.setattr(writer, "_llm_pitches", _no_llm)
    search._cache.clear()
    yield
    search._cache.clear()