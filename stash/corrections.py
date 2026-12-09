"""Users fixing what the reader got wrong, kept as an online eval. Owner: Person B.

When someone corrects a saved card (a wrong date, price, venue or age rule), the
event is updated and each changed field is recorded: as a Langfuse score on the
trace, and in Firestore across all users. quality() reads those records back as
how often each field needed fixing and from which kind of source, which says
where the extraction prompt needs work next. Corrected events go back to
unverified so the next listing check uses the fixed details.
"""

from collections import Counter
from datetime import datetime, timezone

from schemas import Event
from stash import store
from tracing import observe, score

FIELDS = ("title", "start", "venue", "address", "price_min", "price_max", "age_rule")
LABEL = {"title": "title", "start": "date and time", "venue": "venue", "address": "address",
         "price_min": "price", "price_max": "price", "age_rule": "age rule"}


@observe(name="user_correction")
def apply(user: str, event_id: str, fix: dict) -> tuple[Event | None, list[str]]:
    """Apply the user's fix. Returns the event and the fields that actually changed."""
    event = store.get_event(user, event_id)
    if event is None:
        return None, []
    changed = []
    for field in FIELDS:
        if field not in fix:
            continue
        old, new = getattr(event, field), fix[field]
        if field == "start" and isinstance(new, str):
            new = datetime.fromisoformat(new) if new else None
        if field == "title" and not (new or "").strip():
            continue
        if old == new:
            continue
        setattr(event, field, new)
        changed.append(field)
        if field != "price_max" or "price_min" not in changed:   # a price counts once
            store.add_correction({"field": field, "old": _plain(old), "new": _plain(new),
                                  "source_type": event.source_type, "event_id": event.id,
                                  "at": datetime.now(timezone.utc)})
    if not changed:
        return event, []
    if "age_rule" in changed:
        event.age_evidence_quote = ""
    if {"price_min", "price_max"} & set(changed) and event.price_max is not None \
            and event.price_min is not None and event.price_max < event.price_min:
        event.price_max = event.price_min
    labels = sorted({LABEL[f] for f in changed})
    event.intake_notes.append(f"You corrected the {', '.join(labels)}.")
    event.confidence = 1.0
    event.verify_status = "unverified"
    store.save_event(user, event)
    # Online eval: one score per corrected field, so Langfuse can chart them by name.
    for label in labels:
        score(f"corrected_{label.replace(' ', '_')}", 1.0, f"{event.source_type}: {event.title}"[:200])
    return event, changed


def quality(limit: int = 500) -> dict:
    """How often each field needed fixing, overall and by source type."""
    records = store.list_corrections(limit)
    by_field = Counter(LABEL.get(r["field"], r["field"]) for r in records)
    by_source = Counter(r.get("source_type", "") for r in records)
    return {"corrections": len(records),
            "events_corrected": len({r.get("event_id") for r in records}),
            "by_field": dict(by_field.most_common()),
            "by_source": dict(by_source.most_common()),
            "latest": [{k: r.get(k) for k in ("field", "old", "new", "source_type")}
                       for r in records[:10]]}


def _plain(value):
    return value.isoformat() if isinstance(value, datetime) else value
