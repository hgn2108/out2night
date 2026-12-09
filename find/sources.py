"""Source sub-agents: one function per event source. Owner: Person A.

Each fetcher takes the request and its constraints and returns raw records,
which find/normalize.py turns into Events. Each one raises on failure; the
fan-out in find/search.py turns failures and timeouts into fixture fallbacks.

- ticketmaster:   Ticketmaster Discovery API (needs TICKETMASTER_API_KEY)
- nyc_open_data:  NYC Open Data (Socrata). Default: NYC Permitted Event
                  Information (tvpp-9vvx: street fairs, festivals, markets,
                  plaza events), which is kept current. The NYC Parks Events
                  Listing (fudw-fgrp) stopped updating in 2021.
- web_search:     Gemini with Google Search grounding, asked for JSON
"""

import json
import os
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests
from google.genai import types

from llm import MODEL, client
from schemas import Constraints

NYC = ZoneInfo("America/New_York")
HTTP_TIMEOUT = 9          # seconds; the fan-out gives each source 10 in total
TM_URL = "https://app.ticketmaster.com/discovery/v2/events.json"
TM_NYC_DMA = "345"        # Ticketmaster's market id for New York
SOCRATA_URL = "https://data.cityofnewyork.us/resource/{dataset}.json"


class SourceSkipped(Exception):
    """The source is not configured (no key); not an error worth alarming about."""


def _window(c: Constraints | None) -> tuple[datetime, datetime]:
    now = datetime.now(NYC).replace(tzinfo=None)
    start = (c.window_start if c and c.window_start else now)
    end = (c.window_end if c and c.window_end else now + timedelta(days=7))
    return max(start, now - timedelta(hours=1)), end


def _utc(local: datetime) -> str:
    return local.replace(tzinfo=NYC).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_ticketmaster(query: str, keyword: str, c: Constraints | None) -> list[dict]:
    key = os.environ.get("TICKETMASTER_API_KEY")
    if not key:
        raise SourceSkipped("TICKETMASTER_API_KEY not set")
    start, end = _window(c)
    params = {
        "apikey": key, "dmaId": TM_NYC_DMA, "size": 50, "sort": "date,asc",
        "startDateTime": _utc(start), "endDateTime": _utc(end),
    }
    if keyword:
        params["keyword"] = keyword
    resp = requests.get(TM_URL, params=params, timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    return resp.json().get("_embedded", {}).get("events", [])


def fetch_open_data(query: str, keyword: str, c: Constraints | None) -> list[dict]:
    dataset = os.environ.get("NYC_EVENTS_DATASET", "tvpp-9vvx")
    date_field = os.environ.get("NYC_EVENTS_DATE_FIELD", "start_date_time")
    start, end = _window(c)
    params = {
        "$where": f"{date_field} between '{start:%Y-%m-%dT00:00:00}' and '{end:%Y-%m-%dT23:59:59}'",
        "$limit": 200,
    }
    if keyword:
        params["$q"] = keyword
    params["$order"] = date_field
    headers = {}
    if token := os.environ.get("SOCRATA_APP_TOKEN"):
        headers["X-App-Token"] = token
    resp = requests.get(SOCRATA_URL.format(dataset=dataset), params=params,
                        headers=headers, timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    rows = resp.json()
    for row in rows:
        row["_dataset"] = dataset            # lets the normalizer link back to the record
    return rows


GROUNDING_PROMPT = """Find real events in New York City that match this request: {query}
Dates: {start:%A %B %d, %Y} to {end:%A %B %d, %Y}.

Return only a JSON array (no prose) of up to 8 events. Each object has:
title, start (YYYY-MM-DDTHH:MM:SS, local NYC time), date_text (as the page writes it),
venue, neighborhood, borough, price_min, price_max (numbers in dollars, null if not
stated), price_note, age_rule ("21_plus", "18_plus", "all_ages" or "not_stated"),
age_evidence_quote (the exact words that state the age rule, or ""),
category, url (the event's own page), evidence (the line the date was read from).

Only include events whose page you actually found. Use "not_stated" unless the page
states an age rule in words."""


def fetch_web_search(query: str, keyword: str, c: Constraints | None) -> list[dict]:
    if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_GENAI_USE_VERTEXAI")):
        raise SourceSkipped("no Gemini key")
    start, end = _window(c)
    response = client().models.generate_content(
        model=MODEL,
        contents=GROUNDING_PROMPT.format(query=query, start=start, end=end),
        config=types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0,
            thinking_config=types.ThinkingConfig(thinking_budget=512),
        ),
    )
    return parse_json_array(response.text or "")


def parse_json_array(text: str) -> list[dict]:
    """Read a JSON array out of model text that may be wrapped in a code fence."""
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
        return []
    try:
        items = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return []
    return [i for i in items if isinstance(i, dict)]