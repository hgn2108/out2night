"""HTTP endpoints for the stash."""

import hmac
import os
from datetime import datetime

from fastapi import APIRouter, File, Form, Header, HTTPException, UploadFile

from pydantic import BaseModel, Field

from schemas import AgeRule, Event
from stash import actions, corrections, dedupe, nights, rechecker, store, tastes
from stash.critic import fill_missing, verify
from stash.intake import IntakeError, extract_events
from stash.verdict import now_nyc, verdict
from tracing import observe

router = APIRouter(prefix="/stash", tags=["stash"])

# Below this confidence, or with no readable date, the event is shown for the
# user to confirm before it is saved.
CONFIRM_BELOW = 0.6


def _card(event: Event, user: str, youngest_age: int | None) -> dict:
    return {"event": event.model_dump(mode="json"),
            "verdict": verdict(event, youngest_age, store.list_stash(user))}


@router.post("")
async def share(
    file: UploadFile | None = File(None),
    url: str = Form(""),
    text: str = Form(""),
    youngest_age: int | None = Form(None),
    x_user: str = Header("guest"),
):
    """Read a shared screenshot, link or caption and add it to the stash."""
    image = await file.read() if file else None
    try:
        events = extract_events(image=image, mime_type=(file.content_type if file else "") or "image/png",
                                url=url, text=text)
    except IntakeError as e:
        raise HTTPException(status_code=422, detail=str(e))

    if len(events) > 1:
        # A flyer with several dates or shows: the user picks which to keep.
        return {"saved": False, "events": [_card(e, x_user, youngest_age) for e in events]}
    event = events[0]
    needs_confirm = event.confidence < CONFIRM_BELOW or event.start is None
    merged = ""
    if not needs_confirm:
        event, merged = dedupe.save(x_user, event)
    return {**_card(event, x_user, youngest_age), "saved": not needs_confirm, "merged": merged}


@router.post("/save")
def save(event: Event, youngest_age: int | None = None, x_user: str = Header("guest")):
    """Save an event the user has confirmed or corrected."""
    event, merged = dedupe.save(x_user, event)
    return {**_card(event, x_user, youngest_age), "saved": True, "merged": merged}


@router.get("")
def list_all(youngest_age: int | None = None, x_user: str = Header("guest")):
    today = now_nyc().date()
    events = store.list_stash(x_user)
    events.sort(key=lambda e: bool(e.start and e.start.date() < today))  # past events last
    return [_card(e, x_user, youngest_age) for e in events]


@router.get("/nights")
def get_nights(youngest_age: int | None = None, budget: float | None = None,
               x_user: str = Header("guest")):
    """A plan for each upcoming saved event or pair: food or drinks nearby, then the event."""
    saved = tastes.profile(x_user)
    if budget is None:
        budget = saved.get("budget")
    return nights.plans(store.list_stash(x_user), youngest_age, budget, friends=saved["friends"])


class ProposeRequest(BaseModel):
    kind: actions.ActionKind
    event_ids: list[str]
    youngest_age: int | None = None
    stop: actions.FoodStop | None = None   # dinner or drinks from /stash/nights


@router.post("/actions")
def propose_action(req: ProposeRequest, x_user: str = Header("guest")):
    """Prepare a calendar file or group text and wait for approval. Nothing runs yet."""
    events = [e for e in store.list_stash(x_user) if e.id in req.event_ids]
    try:
        action = actions.propose(req.kind, events, req.youngest_age, req.stop)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    store.save_action(x_user, action.id, action.model_dump())
    return {"status": "awaiting_approval", "action": action.model_dump()}


@router.post("/actions/{action_id}/{decision}")
def resolve_action(action_id: str, decision: str, x_user: str = Header("guest")):
    """Approve or reject a proposed action. Approving releases its payload."""
    if decision not in ("approve", "reject"):
        raise HTTPException(status_code=404, detail="Use approve or reject.")
    action = store.pop_action(x_user, action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="That action is no longer waiting.")
    if action.get("trace_id"):
        _record_decision(action, decision, langfuse_trace_id=action["trace_id"])
    else:
        _record_decision(action, decision)
    if decision == "reject":
        return {"status": "rejected", "action_id": action_id}
    tastes.remember_action(x_user, action["event_ids"])
    return {"status": "approved", "action": action}


@observe(name="approval")
def _record_decision(action: dict, decision: str) -> dict:
    """Put the user's decision in the trace next to the proposal it answers."""
    return {"action_id": action["id"], "kind": action["kind"], "decision": decision}


class Friend(BaseModel):
    name: str = Field("", max_length=40)
    start: str = Field("", max_length=120)   # neighborhood or address they leave from


class Settings(BaseModel):
    youngest_age: int | None = None
    budget: float | None = None
    friends: list[Friend] | None = Field(None, max_length=8)


@router.get("/profile")
def get_profile(x_user: str = Header("guest")):
    """What this user tends to save, and the group settings they last used."""
    return tastes.profile(x_user)


@router.put("/profile")
def put_profile(settings: Settings, x_user: str = Header("guest")):
    tastes.remember_settings(x_user, settings.model_dump(exclude_unset=True))
    return tastes.profile(x_user)


@router.post("/recheck")
def recheck(x_recheck_token: str = Header("")):
    """Called by Cloud Scheduler. Re-checks the stalest upcoming events across all users."""
    token = os.environ.get("RECHECK_TOKEN", "")
    if not token or not hmac.compare_digest(token, x_recheck_token):
        raise HTTPException(status_code=403, detail="Not allowed.")
    return rechecker.sweep()


@router.post("/recheck/mine")
def recheck_mine(x_user: str = Header("guest")):
    """Run the background re-checker now on this user's stash."""
    return rechecker.sweep_user(x_user)


@router.get("/inbox")
def inbox(x_user: str = Header("guest")):
    return store.list_notices(x_user)


@router.post("/inbox/{notice_id}/read")
def read_notice(notice_id: str, x_user: str = Header("guest")):
    store.mark_read(x_user, notice_id)
    return {"ok": True}


@router.post("/{event_id}/check")
def check(event_id: str, youngest_age: int | None = None, x_user: str = Header("guest")):
    """Run the critic on a saved event and keep what it found."""
    event = store.get_event(x_user, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="That event isn't in your stash.")
    result = verify(event)
    event.verify_status = result.status
    event.checked_at = result.checked_at
    fill_missing(event, result)   # the flyer was silent, so take it from the listing
    store.save_event(x_user, event)
    return {**_card(event, x_user, youngest_age), "check": result.model_dump(mode="json")}


class Fix(BaseModel):
    title: str | None = Field(None, max_length=200)
    start: datetime | None = None
    venue: str | None = Field(None, max_length=200)
    address: str | None = Field(None, max_length=200)
    price_min: float | None = Field(None, ge=0)
    price_max: float | None = Field(None, ge=0)
    age_rule: AgeRule | None = None


@router.get("/quality")
def quality():
    """What users have had to fix in what the reader saved (online eval readout)."""
    return corrections.quality()


@router.patch("/{event_id}")
def fix(event_id: str, body: Fix, youngest_age: int | None = None, x_user: str = Header("guest")):
    """The user corrects a field the reader got wrong."""
    given = body.model_dump(exclude_unset=True)
    if given.get("age_rule") is None:
        given.pop("age_rule", None)
    event, changed = corrections.apply(x_user, event_id, given)
    if event is None:
        raise HTTPException(status_code=404, detail="That event isn't in your stash.")
    return {**_card(event, x_user, youngest_age), "changed": changed}


@router.delete("/{event_id}")
def remove(event_id: str, x_user: str = Header("guest")):
    store.delete_event(x_user, event_id)
    return {"deleted": event_id}
