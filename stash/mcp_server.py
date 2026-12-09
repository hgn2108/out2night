"""The stash as an MCP server, so any MCP client can use it. Owner: Person B.

Served by the same Cloud Run app at /mcp (streamable HTTP). Add it to Claude,
Cursor or another client as a remote server and ask things like "what's in my
stash this weekend?" or "save this link". Every tool takes the same handle as
the web app, so both see the same stash.

Reading and saving are open tools. Texting the group and calendar files are
left out on purpose: they need the approval step in the web app.
"""

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from stash import dedupe, nights, store, tastes
from stash.critic import fill_missing, verify
from stash.intake import IntakeError, extract_events
from stash.verdict import now_nyc, verdict

server = MCPServer(
    name="Out Tonight NYC",
    instructions=(
        "Tools for a group's stash of NYC events saved from screenshots, flyers and links. "
        "Pass the user's stash handle to every tool (the same handle as the web app; "
        "'grader' has a demo stash). youngest_age is the age of the youngest person going, "
        "used to rule out 21+ events."
    ),
)
READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)


def _summary(event, handle: str, youngest_age: int | None, others=None) -> dict:
    v = verdict(event, youngest_age, others if others is not None else store.list_stash(handle))
    return {
        "id": event.id,
        "title": event.title,
        "when": event.start.strftime("%a %b %d, %I:%M %p").replace(" 0", " ") if event.start else
                event.date_text_raw or "date unknown",
        "where": ", ".join(p for p in (event.venue, event.address) if p),
        "price": _price(event),
        "age_rule": event.age_rule,
        "verdict": v["line"],
        "flags": v["flags"],
        "checked": event.verify_status,
        "notes": event.intake_notes,
    }


def _price(event) -> str:
    lo, hi = event.price_min, event.price_max
    if lo is None:
        return "not stated"
    if hi is None or hi == lo:
        return "free" if lo == 0 else f"${lo:g}"
    return f"{'free' if lo == 0 else f'${lo:g}'} to ${hi:g}"


@server.tool(annotations=READ)
def my_stash(handle: str, youngest_age: int | None = None, upcoming_only: bool = True) -> list[dict]:
    """List the events saved in a stash, with whether the group can go to each."""
    events = store.list_stash(handle)
    today = now_nyc().date()
    if upcoming_only:
        events = [e for e in events if not (e.start and e.start.date() < today)]
    events.sort(key=lambda e: (e.start is None, e.start))
    return [_summary(e, handle, youngest_age, events) for e in events]


@server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
def add_to_stash(handle: str, link_or_caption: str, youngest_age: int | None = None) -> dict:
    """Read an event page link or a pasted caption into events and save them.

    A post with several dates or shows saves one event per date. Events with no
    readable date are returned but not saved.
    """
    text = link_or_caption.strip()
    is_link = text.startswith(("http://", "https://")) and " " not in text
    try:
        events = extract_events(url=text if is_link else "", text="" if is_link else text)
    except IntakeError as e:
        return {"saved": [], "error": str(e)}
    saved, unsaved = [], []
    for event in events:
        if event.start is None:
            unsaved.append(_summary(event, handle, youngest_age))
            continue
        event, merged = dedupe.save(handle, event)
        saved.append(_summary(event, handle, youngest_age) | ({"merged": merged} if merged else {}))
    return {"saved": saved, "not_saved_no_date": unsaved}


@server.tool(annotations=READ)
def night_plans(handle: str, youngest_age: int | None = None,
                budget_per_person: float | None = None) -> list[dict]:
    """Plans for the next two weeks: dinner or drinks near each saved event, then the event,
    with cost per person and each friend's transit time there and home."""
    profile = tastes.profile(handle)
    budget = budget_per_person if budget_per_person is not None else profile.get("budget")
    plans = nights.plans(store.list_stash(handle), youngest_age, budget, friends=profile["friends"])
    return [{k: p[k] for k in ("night", "steps", "cost_per_person", "cost_complete", "travel")}
            | {"maps": (p["stop"] or {}).get("maps_url", "")} for p in plans]


@server.tool(annotations=ToolAnnotations(read_only_hint=False, open_world_hint=True))
def check_event(handle: str, event_id: str, youngest_age: int | None = None) -> dict:
    """Look up a saved event's official listing and report anything that disagrees with
    what was saved. Missing price or age rule is filled in from the listing."""
    event = store.get_event(handle, event_id)
    if event is None:
        return {"error": "That event isn't in this stash. Call my_stash for the ids."}
    result = verify(event)
    event.verify_status = result.status
    event.checked_at = result.checked_at
    fill_missing(event, result)
    store.save_event(handle, event)
    return {"event": _summary(event, handle, youngest_age), "status": result.status,
            "listing": result.official_url, "differences": result.diffs}
