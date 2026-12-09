"""Per-user stash of saved events. Owner: Person B.

Stored in Firestore when GOOGLE_CLOUD_PROJECT is set (Cloud Run), otherwise in
memory. The "grader" user starts with real posts read by the extractor
(fixtures/grader_stash.json), so the planner and the README tasks have
something to work on.
"""

import json
import os
from pathlib import Path

from schemas import Event

SEEDED_USER = "grader"
COLLECTION = "out2night_users"
_FIXTURES = Path(__file__).parent.parent / "fixtures" / "grader_stash.json"

_mem: dict[str, dict[str, Event]] = {}
_mem_actions: dict[str, dict[str, dict]] = {}
_mem_inbox: dict[str, dict[str, dict]] = {}
_mem_profile: dict[str, dict] = {}
_db = None


def _firestore():
    global _db
    if _db is None and os.environ.get("GOOGLE_CLOUD_PROJECT"):
        from google.cloud import firestore
        _db = firestore.Client()
    return _db


def _user_doc(user: str):
    return _firestore().collection(COLLECTION).document(user)


def _seed(user: str) -> list[Event]:
    if user != SEEDED_USER:
        return []
    return [Event(**e) for e in json.loads(_FIXTURES.read_text())]


def _ensure_seeded(user: str) -> None:
    """Write the fixture stash for the seeded user the first time it is read."""
    if _firestore():
        doc = _user_doc(user)
        if doc.get().exists:
            return
        doc.set({"seeded": True})
        for event in _seed(user):
            doc.collection("stash").document(event.id).set(event.model_dump(mode="json"))
    elif user not in _mem:
        _mem[user] = {e.id: e for e in _seed(user)}


def list_stash(user: str) -> list[Event]:
    """All events the user has saved, soonest first, undated last."""
    _ensure_seeded(user)
    if _firestore():
        events = [Event(**d.to_dict()) for d in _user_doc(user).collection("stash").stream()]
    else:
        events = list(_mem[user].values())
    return sorted(events, key=lambda e: (e.start is None, e.start or 0, e.title))


def get_event(user: str, event_id: str) -> Event | None:
    return next((e for e in list_stash(user) if e.id == event_id), None)


def save_event(user: str, event: Event) -> Event:
    """Add an event to the user's stash, replacing any with the same id."""
    _ensure_seeded(user)
    if _firestore():
        _user_doc(user).collection("stash").document(event.id).set(event.model_dump(mode="json"))
    else:
        _mem[user][event.id] = event
    return event


def delete_event(user: str, event_id: str) -> None:
    _ensure_seeded(user)
    if _firestore():
        _user_doc(user).collection("stash").document(event_id).delete()
    else:
        _mem[user].pop(event_id, None)


# Proposed actions wait here until the user approves or rejects them.

def save_action(user: str, action_id: str, action: dict) -> None:
    if _firestore():
        _user_doc(user).collection("actions").document(action_id).set(action)
    else:
        _mem_actions.setdefault(user, {})[action_id] = action


def pop_action(user: str, action_id: str) -> dict | None:
    """Return a pending action and remove it, so it can only be resolved once."""
    if _firestore():
        ref = _user_doc(user).collection("actions").document(action_id)
        snap = ref.get()
        if not snap.exists:
            return None
        ref.delete()
        return snap.to_dict()
    return _mem_actions.get(user, {}).pop(action_id, None)


def list_users() -> list[str]:
    if _firestore():
        return [d.id for d in _firestore().collection(COLLECTION).stream()]
    return list(_mem)


# Notices the background re-checker leaves for the user.

def add_notice(user: str, notice: dict) -> bool:
    """Add a notice unless one with the same id exists. Returns whether it was added."""
    if _firestore():
        ref = _user_doc(user).collection("inbox").document(notice["id"])
        if ref.get().exists:
            return False
        ref.set(notice)
        return True
    if notice["id"] in _mem_inbox.get(user, {}):
        return False
    _mem_inbox.setdefault(user, {})[notice["id"]] = notice
    return True


def list_notices(user: str) -> list[dict]:
    """Unread notices, newest first."""
    if _firestore():
        notices = [d.to_dict() for d in _user_doc(user).collection("inbox").stream()]
    else:
        notices = list(_mem_inbox.get(user, {}).values())
    return sorted((n for n in notices if not n.get("read")), key=lambda n: n["created_at"], reverse=True)


def mark_read(user: str, notice_id: str) -> None:
    if _firestore():
        _user_doc(user).collection("inbox").document(notice_id).update({"read": True})
    elif notice_id in _mem_inbox.get(user, {}):
        _mem_inbox[user][notice_id]["read"] = True


# Settings and taste signals kept on the user's own document.

def get_profile(user: str) -> dict:
    if _firestore():
        snap = _user_doc(user).get()
        return (snap.to_dict() or {}).get("profile", {}) if snap.exists else {}
    return dict(_mem_profile.get(user, {}))


def update_profile(user: str, fields: dict) -> None:
    if _firestore():
        _ensure_seeded(user)
        _user_doc(user).set({"profile": fields}, merge=True)
    else:
        _mem_profile.setdefault(user, {}).update(fields)


# Fixes users make to what the reader got wrong, across all users (online eval).
CORRECTIONS = "out2night_corrections"
_mem_corrections: list[dict] = []


def add_correction(record: dict) -> None:
    if _firestore():
        _firestore().collection(CORRECTIONS).add(record)
    else:
        _mem_corrections.append(record)


def list_corrections(limit: int = 500) -> list[dict]:
    if _firestore():
        from google.cloud import firestore
        q = _firestore().collection(CORRECTIONS).order_by("at", direction=firestore.Query.DESCENDING)
        return [d.to_dict() for d in q.limit(limit).stream()]
    return list(reversed(_mem_corrections))[:limit]
