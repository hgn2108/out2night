"""HTTP endpoints for the stash."""

from fastapi import APIRouter, File, Form, Header, HTTPException, UploadFile

from schemas import Event
from stash import store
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


@router.delete("/{event_id}")
def remove(event_id: str, x_user: str = Header("guest")):
    store.delete_event(x_user, event_id)
    return {"deleted": event_id}
