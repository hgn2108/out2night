"""Merge an event shared twice into one card. Owner: Person B.

Friends often share the same party from different posts: the venue's flyer, a
DJ's story, a roundup. The names differ ("SOB's" vs "S.O.B.'s, 204 Varick St",
"Young Money Night" vs "YOUNG MONEY NIGHT NYC"), so this matches named entities
rather than exact strings: the same day, a title that matches once case,
punctuation and filler words are removed, and the same place by name, street
address or Google Maps location. A match fills what the saved copy is missing
and notes anything the two posts disagree on, instead of adding a second card.
"""

import re
from difflib import SequenceMatcher

from schemas import Event
from stash import store
from stash.pairings import _km, _place, _query

FILLER = {"the", "a", "an", "nyc", "ny", "new", "york", "presents", "at", "and", "with", "feat",
          "ft", "live", "edition", "official", "2026", "2027"}
TITLE_MATCH = 0.8
SAME_PLACE_KM = 0.15
NEAR_TIME_MIN = 90


def save(user: str, event: Event) -> tuple[Event, str]:
    """Save the event, or merge it into a saved copy. Returns the saved event and a note
    for the user when it was merged (empty otherwise)."""
    for saved in store.list_stash(user):
        if saved.id != event.id and same_event(saved, event):
            note = merge(saved, event)
            store.save_event(user, saved)
            return saved, note
    store.save_event(user, event)
    return event, ""


def same_event(a: Event, b: Event) -> bool:
    if not a.start or not b.start or a.start.date() != b.start.date():
        return False
    if abs((a.start - b.start).total_seconds()) / 60 > NEAR_TIME_MIN and a.start.hour and b.start.hour:
        return False                    # same day, different shows
    if _similar(_words(a.title), _words(b.title)) < TITLE_MATCH:
        return False
    return _same_place(a, b)


def merge(saved: Event, new: Event) -> str:
    """Fill gaps in the saved copy from the new one and note any disagreement."""
    differ = []
    if saved.price_min is None and new.price_min is not None:
        saved.price_min, saved.price_max = new.price_min, new.price_max
        saved.price_note = saved.price_note or new.price_note
    elif new.price_min is not None and new.price_min != saved.price_min:
        differ.append(f"the other post says ${new.price_min:g}")
    if saved.age_rule == "not_stated" and new.age_rule != "not_stated":
        saved.age_rule, saved.age_evidence_quote = new.age_rule, new.age_evidence_quote
    elif new.age_rule not in ("not_stated", saved.age_rule):
        differ.append(f"the other post says {new.age_rule.replace('_plus', '+').replace('_', ' ')}")
    if new.start and saved.start and new.start != saved.start and new.start.hour:
        differ.append(f"the other post says {new.start:%-I:%M %p}".replace(":00", ""))
    for field in ("venue", "address", "neighborhood", "borough", "source_url"):
        if not getattr(saved, field) and getattr(new, field):
            setattr(saved, field, getattr(new, field))
    source = new.source_name or "another post"
    note = f"Shared again from {source}; merged with the copy you already saved."
    if differ:
        note += " The posts disagree: " + ", ".join(differ) + "."
        saved.confidence = min(saved.confidence, 0.5)
    saved.intake_notes.append(note)
    return note


def _words(text: str) -> str:
    text = re.sub(r"&", " and ", (text or "").lower())
    text = re.sub(r"['’.]", "", text)                       # S.O.B.'s -> sobs
    words = re.sub(r"[^a-z0-9]+", " ", text).split()
    return " ".join(w for w in words if w not in FILLER)


def _similar(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    ta, tb = set(a.split()), set(b.split())
    if ta <= tb or tb <= ta:                                # one title contains the other
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def _same_place(a: Event, b: Event) -> bool:
    va, vb = _words(a.venue), _words(b.venue)
    if not (va or a.address) or not (vb or b.address):
        return True                     # one post names no place: the title and day decide
    if va and vb and (va == vb or va in vb or vb in va):
        return True
    na, nb = _street(a.address or a.venue), _street(b.address or b.venue)
    if na and na == nb:
        return True
    pa, pb = _place(_query(a)), _place(_query(b))
    return bool(pa and pb and _km(pa, pb) <= SAME_PLACE_KM)


def _street(text: str) -> str:
    """'204 Varick St, New York' -> '204 varick'."""
    m = re.search(r"\b(\d+[a-z]?)\s+([a-z]+)", (text or "").lower())
    return f"{m.group(1)} {m.group(2)}" if m else ""
