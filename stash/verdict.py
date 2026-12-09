"""One-line verdict for a stashed event: can the group go, and what to watch for."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from schemas import Event
from stash.checks import in_nyc

NYC = ZoneInfo("America/New_York")
MIN_AGE = {"18_plus": 18, "21_plus": 21}
AGE_LABEL = {"18_plus": "18+", "21_plus": "21+", "all_ages": "all ages"}


def now_nyc() -> datetime:
    return datetime.now(NYC).replace(tzinfo=None)


def verdict(event: Event, youngest_age: int | None = None,
            others: list[Event] | None = None, now: datetime | None = None) -> dict:
    """Return {"status": can_go | cannot_go | unclear, "line": str, "flags": [str]}."""
    now = now or now_nyc()
    flags = _flags(event, others or [], now)

    if event.start and event.start.date() < now.date():
        return _result("cannot_go", f"This already happened ({event.start:%a %b %d}).", flags)

    if not in_nyc(event):
        return _result("cannot_go", f"This is in {event.city}, not New York.", flags)

    min_age = MIN_AGE.get(event.age_rule)
    if min_age and youngest_age is not None and youngest_age < min_age:
        return _result("cannot_go",
                       f"It's {AGE_LABEL[event.age_rule]} and the youngest of you is {youngest_age}.",
                       flags)
    if event.start is None:
        return _result("unclear", "I couldn't read the date. Check the post.", flags)
    if event.age_rule == "not_stated" and (youngest_age is None or youngest_age < 21):
        return _result("unclear", "The age rule isn't stated. Check with the venue before you go.",
                       flags)

    age = AGE_LABEL.get(event.age_rule, "age rule not stated")
    return _result("can_go", f"You can go: {age}, {_price(event)}.", flags)


def _result(status: str, line: str, flags: list[str]) -> dict:
    return {"status": status, "line": line, "flags": flags}


def _price(event: Event) -> str:
    if event.price_min is None:
        return "price not stated"
    if event.price_min == 0 and not event.price_max:
        return "free"
    if event.price_max and event.price_max != event.price_min:
        low = "free" if event.price_min == 0 else f"${event.price_min:g}"
        return f"{low} to ${event.price_max:g}"
    return f"${event.price_min:g}"


def _flags(event: Event, others: list[Event], now: datetime) -> list[str]:
    flags = []
    if event.start:
        days = (event.start.date() - now.date()).days
        if days == 0:
            flags.append("Today")
        elif days == 1:
            flags.append("Tomorrow")
        elif 1 < days <= 3:
            flags.append(f"In {days} days")
    if event.price_note:
        flags.append(event.price_note)
    for other in others:
        if other.id == event.id or not (event.start and other.start):
            continue
        if event.start.date() != other.start.date():
            continue
        gap = abs(event.start - other.start)
        if gap < timedelta(hours=1, minutes=30):   # less time than the first event needs
            flags.append(f"Same time as {other.title}")
        elif event.neighborhood and event.neighborhood == other.neighborhood:
            flags.append(f"Same night and neighborhood as {other.title}")
    return flags
