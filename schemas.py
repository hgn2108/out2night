"""Shared contract between the two lanes. Change this file only together.

Lane A (find/) turns a typed request into events and itineraries.
Lane B (stash/) turns shared screenshots, flyers and links into saved events
and verifies them. Both lanes read and write the models below.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

AgeRule = Literal["all_ages", "18_plus", "21_plus", "not_stated"]
SourceType = Literal["search", "screenshot", "link", "text"]
VerifyStatus = Literal["unverified", "confirmed", "conflict", "not_found"]


class Event(BaseModel):
    id: str
    title: str
    start: datetime | None = None          # None when the source gives no usable date
    date_text_raw: str = ""                # the date exactly as the source wrote it
    venue: str = ""
    address: str = ""
    neighborhood: str = ""
    borough: str = ""
    price_min: float | None = None         # None means the source does not state a price
    price_max: float | None = None
    price_note: str = ""                   # fees, door price, drink minimum, "free with RSVP"
    age_rule: AgeRule = "not_stated"
    age_evidence_quote: str = ""           # verbatim text that supports age_rule
    category: str = ""                     # comedy, music, pop-up, ...
    vibe_tags: list[str] = Field(default_factory=list)
    source_type: SourceType = "search"
    source_name: str = ""                  # "ticketmaster", "nyc_open_data", an IG handle, ...
    source_url: str = ""
    evidence_quote: str = ""               # verbatim text the main fields were read from
    confidence: float = 1.0                # 0 to 1, extraction confidence
    verify_status: VerifyStatus = "unverified"
    checked_at: datetime | None = None     # when the critic last checked it
    city: str = ""                         # empty means New York or not stated
    intake_notes: list[str] = Field(default_factory=list)  # what the intake checks found or filled in


class Member(BaseModel):
    name: str = ""
    age: int


class Constraints(BaseModel):
    members: list[Member] = Field(default_factory=list)
    budget_per_person: float | None = None
    window_start: datetime | None = None
    window_end: datetime | None = None
    neighborhood: str = ""
    borough: str = ""

    @property
    def youngest_age(self) -> int | None:
        return min((m.age for m in self.members), default=None)


class Stop(BaseModel):
    kind: Literal["event", "dinner", "travel"]
    title: str
    start: datetime | None = None
    cost_per_person: float = 0.0
    detail: str = ""
    event_id: str | None = None            # set when kind == "event"
    from_stash: bool = False


class Itinerary(BaseModel):
    label: str                             # "Cheapest", "Closest together", "Wildcard"
    reason: str                            # one line on why to pick this one
    stops: list[Stop]
    total_per_person: float
    removed: list[str] = Field(default_factory=list)   # "Title: removed because ..."


class Verdict(BaseModel):
    event_id: str
    status: VerifyStatus
    official_url: str = ""
    diffs: list[str] = Field(default_factory=list)     # "Price: you saved $20, the listing says $25."
    age_rule: AgeRule | None = None        # age rule on the official listing, if it states one
    age_quote: str = ""
    price_min: float | None = None         # price on the official listing, if it states one
    price_max: float | None = None
    checked_at: datetime | None = None
