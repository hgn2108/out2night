"""Actions that need the user's approval before they run. Owner: Person B.

The agent proposes an action and stops. Nothing is produced until the user has
seen the exact payload and approved it.
"""

import uuid
from datetime import timedelta
from typing import Literal

from google.genai import types
from pydantic import BaseModel

from llm import MODEL, client
from schemas import Event
from stash.verdict import AGE_LABEL, _price, now_nyc
from tracing import current_trace_id, observe

ActionKind = Literal["calendar", "group_text"]


class Action(BaseModel):
    id: str
    kind: ActionKind
    event_ids: list[str]
    summary: str          # one line shown above the payload
    payload: str          # exactly what will be written or sent
    filename: str = ""
    trace_id: str = ""    # so the approval is recorded in the same trace as the proposal


@observe(name="propose_action")
def propose(kind: ActionKind, events: list[Event], youngest_age: int | None = None) -> Action:
    """Build the action and its payload without running it."""
    if not events:
        raise ValueError("Pick at least one event.")
    ids = [e.id for e in events]
    action = _build(kind, events, ids, youngest_age)
    action.trace_id = current_trace_id()
    return action


def _build(kind: ActionKind, events: list[Event], ids: list[str], youngest_age: int | None) -> Action:
    if kind == "calendar":
        undated = [e.title for e in events if e.start is None]
        if undated:
            raise ValueError(f"No date for: {', '.join(undated)}. Fix the date before adding it.")
        n = len(events)
        return Action(id=uuid.uuid4().hex[:12], kind=kind, event_ids=ids,
                      summary=f"Create a calendar file with {n} event{'s' if n > 1 else ''}",
                      payload=_ics(events), filename="out-tonight.ics")
    return Action(id=uuid.uuid4().hex[:12], kind=kind, event_ids=ids,
                  summary="Draft this message for your group chat",
                  payload=_group_text(events, youngest_age))


def _ics(events: list[Event]) -> str:
    stamp = now_nyc().strftime("%Y%m%dT%H%M%S")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Out Tonight NYC//EN"]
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
proposing the plan below. Plain and casual, under 60 words, no emojis, no hashtags. Include \
the day and time, the place, the price and the age rule. Use only the facts given; if a fact \
says "not stated", say that someone should check it."""


@observe(name="draft_group_text")
def _group_text(events: list[Event], youngest_age: int | None) -> str:
    facts = []
    for e in events:
        when = f"{e.start:%A %b %d at %I:%M %p}" if e.start else (e.date_text_raw or "date not stated")
        where = ", ".join(p for p in (e.venue, e.neighborhood) if p) or "place not stated"
        facts.append(f"- {e.title}: {when}; {where}; price {_price(e)}"
                     f"{' (' + e.price_note + ')' if e.price_note else ''}; "
                     f"age rule {AGE_LABEL.get(e.age_rule, 'not stated')}")
    if youngest_age is not None:
        facts.append(f"The youngest person in the group is {youngest_age}.")
    response = client().models.generate_content(
        model=MODEL,
        contents="\n".join(facts),
        config=types.GenerateContentConfig(
            system_instruction=TEXT_PROMPT, temperature=0.7,
            thinking_config=types.ThinkingConfig(thinking_level="minimal")),
    )
    return (response.text or "").strip()
