"""Taste memory: what a user tends to save, kept with their group settings. Owner: Person B.

Tastes are counted from the category and vibe tags of everything in the stash.
An event the user went on to text the group about or add to their calendar
counts three times, since acting on a save says more than saving. The result
is stored on the user's Firestore document with the youngest age, budget and
friends they last set, so a new session or device starts where they left off, and
the planner can read it through profile().
"""

from collections import Counter

from stash import store

ACTED_WEIGHT = 3
TOP = 5
# Tags about timing or status, not about what someone likes.
NOT_TASTES = {"ends soon", "past event", "late", "late night", "tonight", "this weekend",
              "free", "rsvp", "21+", "18+", "all ages", "other", "event"}


def profile(user: str) -> dict:
    """Youngest age, budget and top tastes for this user."""
    saved = store.get_profile(user)
    events = store.list_stash(user)
    acted = set(saved.get("acted_on", []))
    counts: Counter[str] = Counter()
    for event in events:
        weight = ACTED_WEIGHT if event.id in acted else 1
        tags = {t.strip().lower() for t in [event.category, *event.vibe_tags] if t and t.strip()}
        for tag in tags - NOT_TASTES:
            counts[tag] += weight
    tastes = [tag for tag, n in counts.most_common(TOP) if n > 1 or len(events) < 4]
    return {
        "youngest_age": saved.get("youngest_age"),
        "budget": saved.get("budget"),
        "friends": saved.get("friends", []),
        "tastes": tastes,
        "saved": len(events),
        "acted_on": len(acted & {e.id for e in events}),
    }


def remember_action(user: str, event_ids: list[str]) -> None:
    """The user approved a group text or calendar file for these events."""
    acted = set(store.get_profile(user).get("acted_on", []))
    store.update_profile(user, {"acted_on": sorted(acted | set(event_ids))})


def remember_settings(user: str, settings: dict) -> None:
    """Keep the youngest age, budget and friends the user set. Only the given keys change."""
    keys = ("youngest_age", "budget", "friends")
    store.update_profile(user, {k: settings[k] for k in keys if k in settings})
