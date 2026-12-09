"""Shared test setup: no test reaches a live event source or pays for a Gemini search."""

import pytest

from find import search, sources


def _skipped(query, keyword, c):
    raise sources.SourceSkipped("disabled in tests")


@pytest.fixture(autouse=True)
def no_live_sources(monkeypatch):
    for name, (_, to_event) in list(search.SOURCES.items()):
        monkeypatch.setitem(search.SOURCES, name, (_skipped, to_event))
    search._cache.clear()
    yield
    search._cache.clear()