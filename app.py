import uuid
from contextlib import asynccontextmanager
from datetime import datetime

from dotenv import load_dotenv

load_dotenv()  # load .env before agent reads env vars

import tracing  # noqa: E402

tracing.setup()

from fastapi import FastAPI, Header, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from find.constraints import NYC, parse_constraints  # noqa: E402
from find.effort import pick_effort  # noqa: E402
from find.planner import plan_with_removed  # noqa: E402
from find.prompts import build_system_prompt, tastes_from  # noqa: E402
from find.review import complete, review  # noqa: E402
from find.router import Route, route  # noqa: E402
from find.search import matches_query, search_with_status  # noqa: E402
from find.writer import write_reasons  # noqa: E402
from schemas import Itinerary  # noqa: E402
from stash import dedupe, store  # noqa: E402
from stash.intake import IntakeError, extract_event  # noqa: E402
from stash.api import router as stash_router  # noqa: E402
from stash.mcp_server import server as mcp_server  # noqa: E402

MAX_REMOVED_SHOWN = 8

# The stash as an MCP server at /mcp (stateless, so it works across Cloud Run instances).
mcp_app = mcp_server.streamable_http_app(streamable_http_path="/mcp", stateless_http=True,
                                         json_response=True, host="0.0.0.0")


@asynccontextmanager
async def lifespan(_app):
    async with mcp_server.session_manager.run():
        yield


app = FastAPI(title="Out Tonight NYC", lifespan=lifespan)
app.router.routes.extend(mcp_app.routes)
app.mount("/static", StaticFiles(directory="static"), name="static")
app.include_router(stash_router)


@app.middleware("http")
async def trace_user(request: Request, call_next):
    """Tag traces with the stash handle, and send them before Cloud Run idles the CPU."""
    user = request.headers.get("x-user", "guest")
    with tracing.propagate_attributes(user_id=user):
        response = await call_next(request)
    if request.method != "GET":
        tracing.flush()
    return response


class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None


@app.get("/")
def index():
    return FileResponse("static/index.html")


@app.post("/chat")
def chat(req: ChatRequest, x_user: str = Header(store.SEEDED_USER)):
    # The chat page sends no user yet, so it plans against the seeded demo stash.
    session_id = req.session_id or str(uuid.uuid4())
    try:
        r = route(req.message)
        reply, data = handle(r, req.message, x_user)
        steps = [{"name": "route", "args": {"message": req.message}, "result": {"route": r.value}}]
        if "sources" in data:
            steps.append({"name": "search_events", "args": {"query": req.message},
                          "result": data["sources"]})
        if "effort" in data:
            steps.append({"name": "write_plans", "args": {"effort": data["effort"]},
                          "result": {"system_prompt": data["system_prompt"]}})
    except Exception as e:
        if "RESOURCE_EXHAUSTED" in str(e) or "429" in str(e):
            raise HTTPException(
                status_code=429,
                detail="I've reached my daily limit. Please try again later.",
            )
        raise HTTPException(status_code=500, detail=str(e))
    return {"response": reply, "session_id": session_id, "route": r.value,
            "tool_calls": steps, **data}


@tracing.observe(name="find_turn")
def handle(r: Route, message: str, user: str) -> tuple[str, dict]:
    """Send the message to the part of the app the router picked."""
    if r is Route.STASH_INTAKE:
        url = next((w for w in message.split() if w.startswith("http")), "")
        try:
            event = extract_event(url=url) if url else extract_event(text=message)
        except IntakeError as e:
            return str(e), {}
        event, merged = dedupe.save(user, event)
        if merged:
            return f"Already in your stash: {event.title}. {merged}", {"events": [event.model_dump(mode="json")]}
        return f"Saved to your stash: {event.title}", {"events": [event.model_dump(mode="json")]}

    if r is Route.STASH_QUESTION:
        items = store.list_stash(user)
        lines = [f"- {e.title} ({e.date_text_raw or e.start})" for e in items]
        reply = "Your stash:\n" + "\n".join(lines) if lines else "Your stash is empty."
        return reply, {"events": [e.model_dump(mode="json") for e in items]}

    # search and plan: stash items first, search results fill the gaps.
    c, notes = parse_constraints(message)
    saved = store.list_stash(user)
    stash = [e for e in saved if matches_query(e, message)]
    events, source_status = search_with_status(message, c)
    notes += complete(events, c)
    plans, removed = plan_with_removed(stash + events, c, {e.id for e in stash})
    plans, critic_removed, conflict = review(plans, stash + events, c.budget_per_person)

    # Dynamic instructions and dynamic reasoning effort, then Gemini writes the pitches.
    effort = pick_effort(r.value, c, critic_conflict=conflict)
    prompt = build_system_prompt(datetime.now(NYC).date(), c, tastes_from(saved))
    plans = write_reasons(plans, prompt, effort.thinking_budget)

    return format_reply(plans, removed + critic_removed, notes), {
        "sources": source_status,
        "effort": {"level": effort.level, "thinking_budget": effort.thinking_budget, "why": effort.why},
        "system_prompt": prompt,
        "constraints": c.model_dump(mode="json"),
        "notes": notes,
        "removed": removed + critic_removed,
        "itineraries": [p.model_dump(mode="json") for p in plans],
    }


def format_reply(plans: list[Itinerary], removed: list[str], notes: list[str]) -> str:
    if plans:
        out = [f"Here are {len(plans)} plans:"]
    else:
        out = ["I couldn't build a plan that fits everyone. Try another day or a bigger budget."]
    for i, p in enumerate(plans, 1):
        out.append(f"\n{i}. {p.label}: ${p.total_per_person:.2f} per person")
        out.append(f"   {p.reason}")
        for s in p.stops:
            time = f"{s.start:%a %-I:%M%p} " if s.start else ""
            star = " ⭐ from your stash" if s.from_stash else ""
            out.append(f"   - {time}{s.title} (${s.cost_per_person:.2f}){star}")
            if s.detail:
                out.append(f"     {s.detail}")
    if removed:
        out.append("\nRemoved:")
        out += [f"- {line}" for line in removed[:MAX_REMOVED_SHOWN]]
        if len(removed) > MAX_REMOVED_SHOWN:
            out.append(f"- and {len(removed) - MAX_REMOVED_SHOWN} more (see \"removed\" in the response)")
    out += [f"\n{n}" for n in notes]
    return "\n".join(out)