from datetime import datetime

import pytest

from schemas import Event
from stash import corrections, store


@pytest.fixture(autouse=True)
def memory_store(monkeypatch):
    monkeypatch.setattr(store, "_firestore", lambda: None)
    monkeypatch.setattr(store, "_mem_corrections", [])
    store._mem.pop("fix-test", None)


def test_fix_updates_event_and_records_each_field_once():
    store.save_event("fix-test", Event(id="e1", title="Mano Le Tough", start=datetime(2026, 12, 19, 22),
                                       verify_status="confirmed"))
    event, changed = corrections.apply("fix-test", "e1", {
        "start": "2026-12-18T22:00:00", "price_min": 25, "price_max": 25,
        "age_rule": "21_plus", "title": "Mano Le Tough"})
    assert set(changed) == {"start", "price_min", "price_max", "age_rule"}
    assert event.start.day == 18 and event.price_min == 25 and event.verify_status == "unverified"
    q = corrections.quality()
    assert q["corrections"] == 3 and q["by_field"] == {"date and time": 1, "price": 1, "age rule": 1}


def test_no_change_records_nothing():
    store.save_event("fix-test", Event(id="e2", title="Jazz", price_min=10))
    _, changed = corrections.apply("fix-test", "e2", {"price_min": 10})
    assert changed == [] and corrections.quality()["corrections"] == 0
