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
                  (three wordings of the request run at the same time)
"""

import contextvars
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor, wait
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
    try:
        rows = _socrata_window(dataset, date_field, keyword, c)
    except requests.HTTPError as e:
        # A 400 usually means the date column has another name: look it up once and retry.
        if e.response is None or e.response.status_code != 400:
            raise
        found = _find_date_field(dataset)
        if not found or found == date_field:
            raise
        rows = _socrata_window(dataset, found, keyword, c)
    for row in rows:
        row["_dataset"] = dataset            # lets the normalizer link back to the record
    return rows


def _socrata_window(dataset: str, date_field: str, keyword: str, c: Constraints | None) -> list[dict]:
    start, end = _window(c)
    params = {
        "$where": f"{date_field} between '{start:%Y-%m-%dT00:00:00}' and '{end:%Y-%m-%dT23:59:59}'",
        "$order": date_field,
        "$limit": 200,
    }
    if keyword:
        params["$q"] = keyword
    resp = requests.get(SOCRATA_URL.format(dataset=dataset), params=params,
                        headers=_socrata_headers(), timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def _find_date_field(dataset: str) -> str | None:
    """The first column of one sample row whose name and value look like a start date."""
    resp = requests.get(SOCRATA_URL.format(dataset=dataset), params={"$limit": 1},
                        headers=_socrata_headers(), timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    row = (resp.json() or [{}])[0]
    dated = [k for k, v in row.items()
             if "date" in k.lower() and isinstance(v, str) and re.match(r"\d{4}-\d{2}-\d{2}", v)]
    starts = [k for k in dated if "start" in k.lower()]
    return (starts or dated or [None])[0]


def _socrata_headers() -> dict:
    token = os.environ.get("SOCRATA_APP_TOKEN")
    return {"X-App-Token": token} if token else {}


GROUNDING_PROMPT = """Find real events in New York City that match this request: {query}
Dates: {start:%A %B %d, %Y} to {end:%A %B %d, %Y}.

Return only a JSON array (no prose) of up to 12 events. Each object has:
title, start (YYYY-MM-DDTHH:MM:SS, local NYC time), date_text (as the page writes it),
venue, neighborhood, borough, price_min, price_max (numbers in dollars, null if not
stated), price_note, age_rule ("21_plus", "18_plus", "all_ages" or "not_stated"),
age_evidence_quote (the exact words that state the age rule, or ""),
category, url (the event's own page), evidence (the line the date was read from).

Only include events whose page you actually found. Prefer events whose page lists a
ticket price, and always fill in the price when it does. Use "not_stated" unless the
page states an age rule in words."""


WORDINGS_DEADLINE = 24    # seconds; the fan-out allows web search 30 in all


def fetch_web_search(query: str, keyword: str, c: Constraints | None) -> list[dict]:
    """Three grounded searches at once, worded differently, so a narrow request still finds enough."""
    if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_GENAI_USE_VERTEXAI")):
        raise SourceSkipped("no Gemini key")
    start, end = _window(c)
    queries = search_queries(query, keyword, c, start)
    pool = ThreadPoolExecutor(max_workers=len(queries))
    futures = [pool.submit(contextvars.copy_context().run, _try_ground, q, start, end) for q in queries]
    done, _ = wait(futures, timeout=WORDINGS_DEADLINE)
    pool.shutdown(wait=False, cancel_futures=True)     # a slow wording doesn't hold up the others
    outcomes = [f.result() for f in futures if f in done]
    if not outcomes:
        raise TimeoutError(f"no search finished in {WORDINGS_DEADLINE}s")
    items = [i for found, _ in outcomes for i in found]
    errors = [e for _, e in outcomes if e is not None]
    if not items and errors:
        raise errors[0]
    with ThreadPoolExecutor(max_workers=8) as pool:
        urls = list(pool.map(resolve_redirect, [str(i.get("url") or "") for i in items]))
    for item, url in zip(items, urls):
        item["url"] = url
    return items


def search_queries(query: str, keyword: str, c: Constraints | None, start: datetime) -> list[str]:
    """The request as typed, plus two plainer wordings that search engines match more easily."""
    what = keyword or "fun things to do"
    where = (c.neighborhood or c.borough) if c else ""
    where = f"{where}, New York City" if where else "New York City"
    day = f"{start:%A %B %-d %Y}"
    queries = [query, f"{what} events in {where} on {day} with ticket prices"]
    if c and c.budget_per_person == 0:
        queries.append(f"free {what} in {where} {day}")
    elif c and c.budget_per_person:
        queries.append(f"cheap {what} tickets under ${c.budget_per_person:.0f} in {where} {day}")
    else:
        queries.append(f"best {what} in {where} this week")
    return queries


def _try_ground(query: str, start: datetime, end: datetime) -> tuple[list[dict], Exception | None]:
    try:
        return _ground(query, start, end), None
    except Exception as e:                       # one wording failing doesn't sink the others
        return [], e


def _ground(query: str, start: datetime, end: datetime) -> list[dict]:
    response = client().models.generate_content(
        model=MODEL,
        contents=GROUNDING_PROMPT.format(query=query, start=start, end=end),
        config=types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0,
            thinking_config=types.ThinkingConfig(thinking_budget=0),   # keeps each search under 25s
        ),
    )
    text = response.text or ""
    items = parse_json_array(text)
    if not items and "[" not in text:
        raise ValueError(f"no JSON list in the reply: {text[:80]!r}")
    return items




GROUNDING_REDIRECT = "vertexaisearch.cloud.google.com/grounding-api-redirect"


def resolve_redirect(url: str) -> str:
    """Grounding sometimes cites Google's short-lived redirect links: follow one hop to the real page."""
    if GROUNDING_REDIRECT not in url:
        return url
    try:
        resp = requests.head(url, allow_redirects=False, timeout=3)
        return resp.headers.get("Location") or ""
    except requests.RequestException:
        return ""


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