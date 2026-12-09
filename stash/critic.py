"""Check an event against its official listing. Owner: Person B.

The extractor reads what a flyer says. The critic searches the web for the
event's own listing and reports where the two disagree.
"""

import logging
import time
from datetime import datetime
from typing import Literal

from google.genai import types
from pydantic import BaseModel

from llm import MODEL, client
from schemas import Event, Verdict
from stash.verdict import AGE_LABEL, now_nyc
from tracing import observe, score

# At full reasoning effort the search call runs past a minute. Low effort usually
# takes 10 to 20 seconds but sometimes stalls, so a stalled search is retried once
# at minimal effort, which is faster and still finds the main listing.
TIMEOUT = types.HttpOptions(timeout=60_000)
SEARCH_TRIES = [("low", 35_000), ("minimal", 30_000)]
READ_EFFORT = types.ThinkingConfig(thinking_level="minimal")

log = logging.getLogger("uvicorn.error")

SEARCH_PROMPT = """Find the official listing or ticket page for this event in New York City.

Event: {title}
Venue: {venue}
Saved date: {date}

The saved date may be wrong, so search by the event and venue, not the date. Report the page's \
URL and what it says: the date and start time, the ticket or cover price, the age restriction in \
its exact words, and whether it is sold out, cancelled or postponed. Use a page about this same \
event at this venue, even if its date differs from the saved one. For a recurring event, report \
the occurrence closest to the saved date. If you cannot find one, say NOT FOUND. \
Answer in under 120 words."""


class Listing(BaseModel):
    found: bool
    official_url: str
    start: str | None
    price_min: float | None
    price_max: float | None
    age_rule: Literal["all_ages", "18_plus", "21_plus", "not_stated"]
    age_quote: str
    availability: Literal["on_sale", "sold_out", "cancelled", "postponed", "unknown"]


READ_PROMPT = """Below is a report about an event's official listing. Copy its facts into the \
fields. found is false if the report says no listing was found. Use null or not_stated for \
anything the report does not state. start is ISO 8601 local time."""


@observe(name="critic")
def verify(event: Event) -> Verdict:
    """Return whether the event's date, price and age rule match its official listing."""
    checked_at = now_nyc()
    started = time.monotonic()
    try:
        report, url = _search(event)
        listing = _read(report)
    except Exception:
        log.exception("critic failed for %s after %.1fs", event.id, time.monotonic() - started)
        return Verdict(event_id=event.id, status="unverified", checked_at=checked_at,
                       diffs=["I couldn't check the listing just now. Try again."])
    if listing is None or not listing.found:
        score("critic_listing_found", 0.0)
        return Verdict(event_id=event.id, status="not_found", checked_at=checked_at)

    conflicts = _compare(event, listing)
    # Online eval: how often what was saved matches the official listing.
    score("critic_listing_found", 1.0)
    score("critic_agrees", float(not conflicts), "; ".join(conflicts))
    return Verdict(
        event_id=event.id,
        status="conflict" if conflicts else "confirmed",
        official_url=listing.official_url or url,
        diffs=conflicts,
        age_rule=None if listing.age_rule == "not_stated" else listing.age_rule,
        age_quote=listing.age_quote,
        price_min=listing.price_min,
        price_max=listing.price_max,
        checked_at=checked_at,
    )


def fill_missing(event: Event, result: Verdict) -> list[str]:
    """Copy the price and age rule from the listing when the flyer left them out."""
    filled = []
    if event.age_rule == "not_stated" and result.age_rule:
        event.age_rule = result.age_rule
        event.age_evidence_quote = result.age_quote or "stated on the official listing"
        filled.append(f"age rule ({AGE_LABEL[result.age_rule]})")
    if event.price_min is None and result.price_min is not None:
        event.price_min, event.price_max = result.price_min, result.price_max
        low, high = result.price_min, result.price_max
        filled.append(f"price (${low:g}" + (f" to ${high:g})" if high and high != low else ")"))
    if filled:
        event.intake_notes.append(f"Filled in from the official listing: {' and '.join(filled)}.")
    return filled


@observe(name="critic_search")
def _search(event: Event) -> tuple[str, str]:
    date = f"{event.start:%A %B %d, %Y}" if event.start else event.date_text_raw
    prompt = SEARCH_PROMPT.format(title=event.title, venue=event.venue or event.neighborhood,
                                  date=date or "unknown")
    for i, (level, timeout_ms) in enumerate(SEARCH_TRIES):
        try:
            response = client().models.generate_content(
                model=MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    tools=[types.Tool(google_search=types.GoogleSearch())], temperature=0,
                    thinking_config=types.ThinkingConfig(thinking_level=level),
                    http_options=types.HttpOptions(timeout=timeout_ms)),
            )
            break
        except Exception:
            if i == len(SEARCH_TRIES) - 1:
                raise
            log.warning("critic search at %s effort failed for %s, retrying", level, event.id)
    url = ""
    candidate = response.candidates[0] if response.candidates else None
    chunks = (candidate.grounding_metadata.grounding_chunks or []) \
        if candidate and candidate.grounding_metadata else []
    for chunk in chunks:
        if chunk.web and chunk.web.uri:
            url = chunk.web.uri
            break
    return response.text or "NOT FOUND", url


@observe(name="critic_read")
def _read(report: str) -> Listing | None:
    response = client().models.generate_content(
        model=MODEL,
        contents=report,
        config=types.GenerateContentConfig(
            system_instruction=READ_PROMPT, response_mime_type="application/json",
            response_schema=Listing, temperature=0, thinking_config=READ_EFFORT,
            http_options=TIMEOUT),
    )
    return response.parsed


def _compare(event: Event, listing: Listing) -> list[str]:
    """Where the listing contradicts the stashed event. Gaps are filled by fill_missing."""
    conflicts = []

    if listing.availability in ("sold_out", "cancelled", "postponed"):
        conflicts.append(f"The listing says it is {listing.availability.replace('_', ' ')}.")

    listed_start = _parse(listing.start)
    if event.start and listed_start and event.start.date() != listed_start.date():
        conflicts.append(f"Date: you saved {event.start:%a %b %d}, the listing says {listed_start:%a %b %d}.")

    if event.price_min is not None and listing.price_min is not None:
        # Listings with tiered or resale pricing report different floors on each search,
        # so only flag a price that falls outside the listed range.
        low, high = listing.price_min, max(listing.price_max or listing.price_min, listing.price_min)
        if not (low - 1 <= event.price_min <= high + 1):
            listed = f"${low:g}" if high == low else f"${low:g} to ${high:g}"
            conflicts.append(f"Price: you saved ${event.price_min:g}, the listing says {listed}.")

    if listing.age_rule != "not_stated":
        label = AGE_LABEL[listing.age_rule]
        if event.age_rule not in ("not_stated", listing.age_rule):
            conflicts.append(f"Age: you saved {AGE_LABEL[event.age_rule]}, the listing says {label}.")
    return conflicts


def _parse(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value).replace(tzinfo=None) if value else None
    except ValueError:
        return None
