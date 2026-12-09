"""Turn a shared screenshot, flyer, link or caption into an Event. Owner: Person B.

Stub: raises until the multimodal extraction is in.
"""

from schemas import Event


def extract_event(*, image: bytes | None = None, mime_type: str = "image/png",
                  url: str = "", text: str = "") -> Event:
    """Extract one Event from exactly one of image, url or text."""
    raise NotImplementedError("stash intake is not built yet")
