"""Constraint parser: turns a chat message into a Constraints object. Owner: Person A.

"4 of us, one is 20, $40 each, Saturday" becomes four members (one aged 20),
a $40 budget per person and a window covering Saturday night.

Gemini reads the message with structured output and today's date in the
prompt. Dates are computed in code from the date Gemini returns, so the window
is always the same shape. If the Gemini call fails, a regex fallback reads the
common patterns, so planning still works without the LLM.

Ages nobody stated are assumed, and every assumption is returned as a note
so the answer can say what was assumed.
"""

import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from google.genai import types
from pydantic import BaseModel, Field

from llm import MODEL, client
from schemas import Constraints, Member

NYC = ZoneInfo("America/New_York")
LATE_NIGHT_END = time(4, 0)        # a night out runs until 4am the next day
EVENING_START = time(17, 0)        # "tonight", "Friday night" and "evening" start here
NIGHT_WORDS = re.compile(r"\b(tonight|night|evening)\b", re.I)
DEFAULT_DAYS = 7                   # no date given: look at the next week

BOROUGH_OF = {
    "williamsburg": "Brooklyn", "bushwick": "Brooklyn", "greenpoint": "Brooklyn",
    "bed-stuy": "Brooklyn", "bedford-stuyvesant": "Brooklyn", "park slope": "Brooklyn",
    "prospect heights": "Brooklyn", "crown heights": "Brooklyn", "dumbo": "Brooklyn",
    "east village": "Manhattan", "west village": "Manhattan", "lower east side": "Manhattan",
    "les": "Manhattan", "soho": "Manhattan", "chelsea": "Manhattan", "harlem": "Manhattan",
    "midtown": "Manhattan", "upper west side": "Manhattan", "morningside heights": "Manhattan",
    "astoria": "Queens", "long island city": "Queens", "lic": "Queens", "flushing": "Queens",
    "ridgewood": "Queens", "mott haven": "Bronx", "st. george": "Staten Island",
}
BOROUGHS = ["Manhattan", "Brooklyn", "Queens", "Bronx", "Staten Island"]
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
NUMBER_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}


class Parsed(BaseModel):
    """What Gemini reads from the message. Missing facts stay empty."""
    group_size: int | None = Field(None, description="How many people, including the user")
    stated_ages: list[int] = Field(default_factory=list, description="Every age the user states")
    wants_21_plus: bool = Field(False, description="The user asks for 21+ or bar events")
    budget_per_person: float | None = Field(None, description="Dollars per person")
    start_date: str | None = Field(None, description="First day, YYYY-MM-DD")
    end_date: str | None = Field(None, description="Last day, YYYY-MM-DD; same as start for one day")
    neighborhood: str = ""
    borough: str = Field("", description="Manhattan, Brooklyn, Queens, Bronx or Staten Island")


PROMPT = """Read a request for a night out in New York City and fill in the fields.
Today is {today}.

- Turn day words into dates: "tonight" is today, "this Friday" is the coming Friday
  (today if today is Friday), "this weekend" is the coming Friday to Sunday.
- group_size: "4 of us" is 4, "me and two friends" is 3. Leave empty if not said.
- stated_ages: only ages the user states, such as "one is 20". Never guess ages.
- budget_per_person: "$40 each" is 40, "under $30" is 30. A total for the group
  is divided by group_size.
- neighborhood and borough: only if named. Fill borough from a well-known
  neighborhood (Williamsburg is Brooklyn).
"""


def parse_constraints(message: str, today: date | None = None) -> tuple[Constraints, list[str]]:
    """Return the constraints in a message and a list of assumptions made."""
    today = today or datetime.now(NYC).date()
    try:
        parsed = _llm_parse(message, today)
    except Exception:
        parsed = regex_parse(message, today)
    c, notes = build(parsed, today)
    if NIGHT_WORDS.search(message) and c.window_start:
        # "Saturday night" means the evening, not a 6am greenmarket.
        c.window_start = c.window_start.replace(hour=EVENING_START.hour, minute=0)
    return c, notes


def _llm_parse(message: str, today: date) -> Parsed:
    response = client().models.generate_content(
        model=MODEL,
        contents=message,
        config=types.GenerateContentConfig(
            system_instruction=PROMPT.format(today=today.strftime("%A, %B %d, %Y")),
            response_mime_type="application/json",
            response_schema=Parsed,
            temperature=0,
            thinking_config=types.ThinkingConfig(thinking_budget=0),
        ),
    )
    if response.parsed is None:
        raise ValueError("no parse")
    return response.parsed


def build(p: Parsed, today: date) -> tuple[Constraints, list[str]]:
    """Turn parsed facts into Constraints, filling gaps with stated assumptions."""
    notes: list[str] = []

    size = max(p.group_size or 1, len(p.stated_ages))
    unknown = size - len(p.stated_ages)
    # Others in a group are adults when the user names who is younger, or asks for 21+.
    assumed_age = 21 if (p.wants_21_plus or p.stated_ages) else 18
    ages = list(p.stated_ages) + [assumed_age] * unknown
    if unknown:
        who = "you are" if size == 1 else f"{unknown} of {size} people are"
        notes.append(f"Assumed {who} {assumed_age}+, since no age was given.")
    members = [Member(name=f"Person {i + 1}", age=a) for i, a in enumerate(ages)]

    start = _to_date(p.start_date) or today
    end = _to_date(p.end_date) or (start if p.start_date else today + timedelta(days=DEFAULT_DAYS))
    if end < start:
        end = start
    if not p.start_date:
        notes.append(f"No date given, so I looked at the next {DEFAULT_DAYS} days.")

    borough = p.borough if p.borough in BOROUGHS else ""
    if not borough and p.neighborhood:
        borough = BOROUGH_OF.get(p.neighborhood.lower(), "")

    return Constraints(
        members=members,
        budget_per_person=p.budget_per_person,
        window_start=datetime.combine(start, time(0, 0)),
        window_end=datetime.combine(end + timedelta(days=1), LATE_NIGHT_END),
        neighborhood=p.neighborhood,
        borough=borough,
    ), notes


def regex_parse(message: str, today: date) -> Parsed:
    """Fallback reader for the common patterns, used when Gemini is unavailable."""
    text = message.lower()
    p = Parsed()

    if m := re.search(r"\b(\d+|" + "|".join(NUMBER_WORDS) + r") of us\b", text):
        p.group_size = int(m.group(1)) if m.group(1).isdigit() else NUMBER_WORDS[m.group(1)]
    p.stated_ages = [int(a) for a in re.findall(r"\b(?:is|are|aged?|age)\s+(\d{2})\b", text)]
    p.wants_21_plus = bool(re.search(r"\b21\s*\+|\b21 and (?:over|up)\b", text))
    if m := re.search(r"\$\s*(\d+(?:\.\d+)?)", text):
        p.budget_per_person = float(m.group(1))

    day = None
    if "tonight" in text or "today" in text:
        day = today
    elif "tomorrow" in text:
        day = today + timedelta(days=1)
    elif "weekend" in text:
        friday = today + timedelta(days=(4 - today.weekday()) % 7)
        p.start_date, p.end_date = friday.isoformat(), (friday + timedelta(days=2)).isoformat()
    else:
        for i, name in enumerate(WEEKDAYS):
            if re.search(rf"\b{name}\b", text):
                day = today + timedelta(days=(i - today.weekday()) % 7)
                break
    if day:
        p.start_date = p.end_date = day.isoformat()

    for name in sorted(BOROUGH_OF, key=len, reverse=True):
        if re.search(rf"\b{re.escape(name)}\b", text):
            p.neighborhood = name.title()
            p.borough = BOROUGH_OF[name]
            break
    else:
        for b in BOROUGHS:
            if b.lower() in text:
                p.borough = b
                break
    return p


def _to_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None