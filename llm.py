"""Gemini client shared by both lanes."""

import os

from google import genai

MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

_client: genai.Client | None = None


def client() -> genai.Client:
    # Uses GEMINI_API_KEY locally, or Vertex AI when GOOGLE_GENAI_USE_VERTEXAI,
    # GOOGLE_CLOUD_PROJECT and GOOGLE_CLOUD_LOCATION are set (Cloud Run).
    global _client
    if _client is None:
        _client = genai.Client()
    return _client
