import uuid

from dotenv import load_dotenv

load_dotenv()  # load .env before agent reads env vars

from fastapi import FastAPI, Header, HTTPException  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from find.constraints import parse_constraints  # noqa: E402
from find.planner import plan_night  # noqa: E402
from find.router import Route, route  # noqa: E402
from find.search import search_events  # noqa: E402
from stash import store  # noqa: E402
from stash.intake import IntakeError, extract_event  # noqa: E402
from stash.api import router as stash_router  # noqa: E402

app = FastAPI(title="NYC Food Agent")
app.mount("/static", StaticFiles(directory="static"), name="static")
app.include_router(stash_router)


class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None


@app.get("/")
def index():
    return FileResponse("static/index.html")


@app.post("/chat")
def chat(req: ChatRequest, x_user: str = Header("guest")):
    session_id = req.session_id or str(uuid.uuid4())
    try:
        r = route(req.message)
        reply, data = _handle(r, req.message, x_user)
    except Exception as e:
        if "RESOURCE_EXHAUSTED" in str(e) or "429" in str(e):
            raise HTTPException(
                status_code=429,
                detail="I've reached my daily limit. Please try again later.",
            )
        raise HTTPException(status_code=500, detail=str(e))
    return {"response": reply, "session_id": session_id, "route": r.value,
            "tool_calls": [{"name": "route", "args": {"message": req.message},
                            "result": {"route": r.value}}], **data}


def _handle(r: Route, message: str, user: str) -> tuple[str, dict]:
    """Send the message to the part of the app the router picked."""
    if r is Route.STASH_INTAKE:
        url = next((w for w in message.split() if w.startswith("http")), "")
        try:
            event = extract_event(url=url) if url else extract_event(text=message)
        except IntakeError as e:
            return str(e), {}
        store.save_event(user, event)
        return f"Saved to your stash: {event.title}", {"events": [event.model_dump(mode="json")]}

    if r is Route.STASH_QUESTION:
        items = store.list_stash(user)
        lines = [f"- {e.title} ({e.date_text_raw or e.start})" for e in items]
        reply = "Your stash:\n" + "\n".join(lines) if lines else "Your stash is empty."
        return reply, {"events": [e.model_dump(mode="json") for e in items]}

    c, notes = parse_constraints(message)
    extra = {"constraints": c.model_dump(mode="json"), "notes": notes}
    note_text = "".join(f"\n_{n}_" for n in notes)

    events = search_events(message, c)
    if r is Route.PLAN:
        # The planner fills in during A5.
        plans = plan_night(events + store.list_stash(user), c)
        return f"{len(plans)} plans found.{note_text}", {
            **extra, "itineraries": [p.model_dump(mode="json") for p in plans]}

    lines = [f"- {e.title}, {e.venue} ({e.neighborhood})" for e in events]
    return "Events:\n" + "\n".join(lines) + note_text, {
        **extra, "events": [e.model_dump(mode="json") for e in events]}