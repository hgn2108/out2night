"""Plan writer: Gemini writes each plan's one-line reason. Owner: Person A.

This is where dynamic instructions and dynamic reasoning effort meet: the
system prompt comes from find/prompts.py and the thinking budget from
find/effort.py. The model only returns text for the "reason" field, matched to
plans by label, so it can never change a stop, a price or an age rule. If the
call fails, the planner's own template reasons stay.
"""

from pydantic import BaseModel

from google.genai import types

from llm import MODEL, client
from schemas import Itinerary
from tracing import observe


class Pitch(BaseModel):
    label: str
    reason: str


@observe(name="write_plans")
def write_reasons(plans: list[Itinerary], system_prompt: str, thinking_budget: int) -> list[Itinerary]:
    if not plans:
        return plans
    try:
        pitches = _llm_pitches(plans, system_prompt, thinking_budget)
    except Exception:
        return plans
    by_label = {p.label: p.reason.strip() for p in pitches if p.reason.strip()}
    return [p.model_copy(update={"reason": by_label.get(p.label, p.reason)[:240]}) for p in plans]


def _llm_pitches(plans: list[Itinerary], system_prompt: str, thinking_budget: int) -> list[Pitch]:
    listing = "\n\n".join(
        f"Plan '{p.label}', ${p.total_per_person:.2f} per person:\n" +
        "\n".join(f"- {s.kind}: {s.title} ({s.detail})" for s in p.stops)
        for p in plans)
    response = client().models.generate_content(
        model=MODEL,
        contents=listing,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            response_mime_type="application/json",
            response_schema=list[Pitch],
            thinking_config=types.ThinkingConfig(thinking_budget=thinking_budget),
        ),
    )
    return response.parsed or []