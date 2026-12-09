"""Langfuse tracing.

setup() records every Gemini call. @observe groups the calls of one step (an
extraction, a critic check, a chat turn) under a named span. With no Langfuse
keys set, both do nothing.
"""

import os

from langfuse import get_client, observe, propagate_attributes

__all__ = ["setup", "observe", "propagate_attributes", "flush", "current_trace_id", "score", "ENABLED"]

ENABLED = bool(os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"))


def setup() -> None:
    if not ENABLED:
        return
    from openinference.instrumentation import TraceConfig
    from openinference.instrumentation.google_genai import GoogleGenAIInstrumentor

    get_client()  # registers Langfuse as the OpenTelemetry exporter
    # Flyer images are large and personal, so traces keep the text but not the pixels.
    GoogleGenAIInstrumentor().instrument(config=TraceConfig(hide_input_images=True))


def current_trace_id() -> str:
    return (get_client().get_current_trace_id() or "") if ENABLED else ""


def score(name: str, value: float, comment: str = "") -> None:
    """Attach a score to the current trace, such as a judge's verdict."""
    if ENABLED:
        get_client().score_current_trace(name=name, value=value, comment=comment or None)


def flush() -> None:
    if ENABLED:
        get_client().flush()
