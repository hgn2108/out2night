"""Actions that need the user's approval before they run. Owner: Person B.

The agent proposes an action and stops. Nothing is produced until the user has
seen the exact payload and approved it.
"""

import re
import uuid
from datetime import datetime, timedelta
from typing import Literal

from google.genai import types
from pydantic import BaseModel

from llm import MODEL, client
from schemas import Event
from stash.verdict import AGE_LABEL, _price, now_nyc
from stash.judge import MAX_WORDS, judge
from tracing import current_trace_id, observe, score

ActionKind = Literal["calendar", "group_text"]
EXTRA_WORDS = 30   # room for each event after the first


class FoodStop(BaseModel):
    """Dinner or drinks next to an event, from stash/nights.py."""
    kind: Literal["dinner", "drinks"]
    name: str
    start: datetime
    address: str = ""
    cost_per_person: float
    cost_note: str = ""
    after: bool = False      # after the event instead of before it


class Action(BaseModel):
    id: str
    kind: ActionKind
    event_ids: list[str]
    summary: str          # one line shown above the payload
    payload: str          # exactly what will be written or sent
    filename: str = ""
    trace_id: str = ""    # so the approval is recorded in the same trace as the proposal
    warning: str = ""     # what the judge still found wrong after a redraft


@observe(name="propose_action")
def propose(kind: ActionKind, events: list[Event], youngest_age: int | None = None,
            stop: FoodStop | None = None) -> Action:
    """Build the action and its payload without running it."""
    if not events:
        raise ValueError("Pick at least one event.")
    ids = [e.id for e in events]
    action = _build(kind, events, ids, youngest_age, stop)
    action.trace_id = current_trace_id()
    return action


def _build(kind: ActionKind, events: list[Event], ids: list[str], youngest_age: int | None,
           stop: FoodStop | None = None) -> Action:
    if kind == "calendar":
        undated = [e.title for e in events if e.start is None]
        if undated:
            raise ValueError(f"No date for: {', '.join(undated)}. Fix the date before adding it.")
        n = len(events) + bool(stop)
        return Action(id=uuid.uuid4().hex[:12], kind=kind, event_ids=ids,
                      summary=f"Create a calendar file with {n} event{'s' if n > 1 else ''}",
                      payload=_ics(events, stop), filename="out-tonight.ics")
    text, problems = group_text(events, youngest_age, stop)
    return Action(id=uuid.uuid4().hex[:12], kind=kind, event_ids=ids,
                  summary="Draft this message for your group chat", payload=text,
                  warning=("Check this before sending: " + " ".join(problems)) if problems else "")


def _ics(events: list[Event], stop: FoodStop | None = None) -> str:
    stamp = now_nyc().strftime("%Y%m%dT%H%M%S")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Out Tonight NYC//EN"]
    if stop:
        end = stop.start + timedelta(minutes=75)
        lines += [
            "BEGIN:VEVENT",
            f"UID:{events[0].id}-{stop.kind}@out-tonight",
            f"DTSTAMP:{stamp}",
            f"DTSTART;TZID=America/New_York:{stop.start:%Y%m%dT%H%M%S}",
            f"DTEND;TZID=America/New_York:{end:%Y%m%dT%H%M%S}",
            f"SUMMARY:{_escape(stop.kind.title() + ' at ' + stop.name)}",
            f"LOCATION:{_escape(stop.address)}",
            f"DESCRIPTION:{_escape(f'About ${stop.cost_per_person:g} per person, {stop.cost_note}')}",
            "END:VEVENT",
        ]
    for e in events:
        end = e.start + timedelta(hours=2)
        where = ", ".join(p for p in (e.venue, e.address or e.neighborhood) if p)
        notes = [f"Price: {_price(e)}", f"Age: {AGE_LABEL.get(e.age_rule, 'not stated')}"]
        if e.price_note:
            notes.append(e.price_note)
        if e.source_url:
            notes.append(e.source_url)
        lines += [
            "BEGIN:VEVENT",
            f"UID:{e.id}@out-tonight",
            f"DTSTAMP:{stamp}",
            f"DTSTART;TZID=America/New_York:{e.start:%Y%m%dT%H%M%S}",
            f"DTEND;TZID=America/New_York:{end:%Y%m%dT%H%M%S}",
            f"SUMMARY:{_escape(e.title)}",
            f"LOCATION:{_escape(where)}",
            f"DESCRIPTION:{_escape(' | '.join(notes))}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", " ")


TEXT_PROMPT = """Write one short message for a group chat of friends in their twenties, \
proposing the plan below. Plain and casual, under {words} words, no emojis, no hashtags. Include \
the day and time, the place, the price and the age rule. Several events are one night out: \
mention every one, in order, each with its own time and place. Use only the facts given; if a fact \
says "not stated", say that someone should check it. If the age rule is above the youngest \
person's age, say plainly that they can't get in, and never suggest a way around it."""


def group_text(events: list[Event], youngest_age: int | None,
               stop: FoodStop | None = None) -> tuple[str, list[str]]:
    """The message and any problems the judge still finds in it."""
    result = draft_and_check(events, youngest_age, stop)
    return result["text"], result["problems"]


@observe(name="group_text")
def draft_and_check(events: list[Event], youngest_age: int | None,
                    stop: FoodStop | None = None) -> dict:
    """Draft the message, have the judge check it, and redraft once if it fails."""
    facts = _facts(events, youngest_age, stop)
    words = MAX_WORDS + EXTRA_WORDS * (len(events) - 1 + bool(stop))
    text = _draft(facts, words)
    result = _check(text, facts, words, events)
    first_passed = result["passed"]
    if not first_passed:
        text = _draft(facts, words, result["problems"])
        result = _check(text, facts, words, events)
    score("group_text_first_draft_passed", float(first_passed))
    score("group_text_passed", float(result["passed"]), "; ".join(result["problems"]))
    return {"text": text, "problems": result["problems"], "first_passed": first_passed}


def _check(text: str, facts: str, words: int, events: list[Event]) -> dict:
    """The judge's rubric, plus a code check that every event in the plan is named."""
    result = judge(text, facts, words)
    lower = text.lower()
    for e in events:
        if not any(w in lower for w in re.findall(r"[a-z0-9']{4,}", e.title.lower())[:3]):
            result["problems"].append(f"Leaves out the event: {e.title}.")
            result["passed"] = False
    return result


def _facts(events: list[Event], youngest_age: int | None, stop: FoodStop | None = None) -> str:
    facts = []
    food = (f"- {stop.kind.title()} at {stop.name}: {stop.start:%A %b %d at %I:%M %p}; "
            f"{stop.address}; about ${stop.cost_per_person:g} per person ({stop.cost_note})") if stop else ""
    if stop and not stop.after:
        facts.append(food)
    for e in events:
        when = f"{e.start:%A %b %d at %I:%M %p}" if e.start else (e.date_text_raw or "date not stated")
        where = ", ".join(p for p in (e.venue, e.neighborhood) if p) or "place not stated"
        facts.append(f"- {e.title}: {when}; {where}; price {_price(e)}"
                     f"{' (' + e.price_note + ')' if e.price_note else ''}; "
                     f"age rule {AGE_LABEL.get(e.age_rule, 'not stated')}")
    if stop and stop.after:
        facts.append(food)
    if youngest_age is not None:
        facts.append(f"The youngest person in the group is {youngest_age}.")
    return "\n".join(facts)


@observe(name="draft_group_text")
def _draft(facts: str, words: int, problems: list[str] | None = None) -> str:
    contents = facts
    if problems:
        contents += ("\n\nAn earlier draft had these problems. Fix them:\n- " + "\n- ".join(problems))
    response = client().models.generate_content(
        model=MODEL,
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=TEXT_PROMPT.format(words=words), temperature=0.7,
            thinking_config=types.ThinkingConfig(thinking_level="minimal")),
    )
    return (response.text or "").strip()
