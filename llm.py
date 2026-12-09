"""Gemini client shared by both lanes."""

import os
import threading

from google import genai

MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

_client: genai.Client | None = None
_lock = threading.Lock()


def client() -> genai.Client:
    # Uses GEMINI_API_KEY locally, or Vertex AI when GOOGLE_GENAI_USE_VERTEXAI,
    # GOOGLE_CLOUD_PROJECT and GOOGLE_CLOUD_LOCATION are set (Cloud Run).
    # The lock matters: two threads each making a client would leave one to be
    # garbage collected, which closes its connection mid-request.
    global _client
    with _lock:
        if _client is None:
            _client = genai.Client()
    return _client
