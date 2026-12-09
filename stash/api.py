"""HTTP endpoints for the stash."""

from fastapi import APIRouter, File, Form, Header, HTTPException, UploadFile

from schemas import Event
from stash import store
from stash.critic import verify
from stash.intake import IntakeError, extract_event
from stash.verdict import now_nyc, verdict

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
        event = extract_event(image=image, mime_type=(file.content_type if file else "") or "image/png",
                              url=url, text=text)
    except IntakeError as e:
        raise HTTPException(status_code=422, detail=str(e))

    needs_confirm = event.confidence < CONFIRM_BELOW or event.start is None
    if not needs_confirm:
        store.save_event(x_user, event)
    return {**_card(event, x_user, youngest_age), "saved": not needs_confirm}


@router.post("/save")
def save(event: Event, youngest_age: int | None = None, x_user: str = Header("guest")):
    """Save an event the user has confirmed or corrected."""
    store.save_event(x_user, event)
    return {**_card(event, x_user, youngest_age), "saved": True}


@router.get("")
def list_all(youngest_age: int | None = None, x_user: str = Header("guest")):
    today = now_nyc().date()
    events = store.list_stash(x_user)
    events.sort(key=lambda e: bool(e.start and e.start.date() < today))  # past events last
    return [_card(e, x_user, youngest_age) for e in events]


@router.post("/{event_id}/check")
def check(event_id: str, youngest_age: int | None = None, x_user: str = Header("guest")):
    """Run the critic on a saved event and keep what it found."""
    event = store.get_event(x_user, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="That event isn't in your stash.")
    result = verify(event)
    event.verify_status = result.status
    if event.age_rule == "not_stated" and result.age_rule:
        # The flyer was silent, so take the age rule from the listing.
        event.age_rule = result.age_rule
        event.age_evidence_quote = result.age_quote or "stated on the official listing"
    store.save_event(x_user, event)
    return {**_card(event, x_user, youngest_age), "check": result.model_dump(mode="json")}


@router.delete("/{event_id}")
def remove(event_id: str, x_user: str = Header("guest")):
    store.delete_event(x_user, event_id)
    return {"deleted": event_id}
