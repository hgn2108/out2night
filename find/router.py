"""Router: decides which part of the app handles a chat message. Owner: Person A.

Four routes:
- search:         find events ("comedy in Brooklyn this Friday")
- stash_intake:   save something the user shared (a link, a pasted caption)
- stash_question: ask about saved items ("what's in my stash?")
- plan:           build a night out for a group ("4 of us, $40 each, Saturday")

A message with an attachment or a URL goes to stash_intake with no LLM call.
Everything else is one small Gemini call with thinking off. If that call
fails, a keyword fallback decides, so the app never stops on the router.
"""

import enum
import re

from google.genai import types

from llm import MODEL, client
from tracing import observe


class Route(str, enum.Enum):
    SEARCH = "search"
    STASH_INTAKE = "stash_intake"
    STASH_QUESTION = "stash_question"
    PLAN = "plan"


PROMPT = """You route messages for an app that plans nights out in New York City.
Reply with exactly one label:

- search: the user wants to find or browse events. One person, or no group details.
  Examples: "21+ comedy in Brooklyn under $30 this Friday", "anything free tonight?"
- plan: the user wants a full night (event plus dinner) or gives group details:
  how many people, ages, a budget each.
  Examples: "4 of us, one is 20, $40 each, Saturday", "plan my Friday night"
- stash_question: the user asks about things they saved or shared earlier.
  Examples: "what's in my stash?", "is the warehouse rave still on?"
- stash_intake: the user pastes an event description or caption to save.
  Examples: "save this: Jazz Night, Fri 8pm, $20 at The Loft"
"""

_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_STASH_WORDS = re.compile(r"\b(stash|saved|i shared|my list)\b", re.IGNORECASE)
_SAVE_WORDS = re.compile(r"^\s*(save|add|stash)\b", re.IGNORECASE)
_PLAN_WORDS = re.compile(
    r"\b(\d+|two|three|four|five|six) of us\b|\bplan\b|\bitinerar|\bnight out\b|"
    r"\bdinner\b|\beach\b|\bper person\b|\bone is \d+|\bgroup\b",
    re.IGNORECASE,
)


@observe(name="route")
def route(message: str, has_attachment: bool = False) -> Route:
    """Pick the route for one chat message."""
    if has_attachment or _URL.search(message):
        return Route.STASH_INTAKE
    try:
        return _llm_route(message)
    except Exception:
        return keyword_route(message)


def _llm_route(message: str) -> Route:
    response = client().models.generate_content(
        model=MODEL,
        contents=message,
        config=types.GenerateContentConfig(
            system_instruction=PROMPT,
            response_mime_type="text/x.enum",
            response_schema=Route,
            temperature=0,
            thinking_config=types.ThinkingConfig(thinking_budget=0),
        ),
    )
    return Route(response.text.strip())


def keyword_route(message: str) -> Route:
    """Rule-based fallback, used when the LLM call fails."""
    if _URL.search(message) or _SAVE_WORDS.search(message):
        return Route.STASH_INTAKE
    if _STASH_WORDS.search(message):
        return Route.STASH_QUESTION
    if _PLAN_WORDS.search(message):
        return Route.PLAN
    return Route.SEARCH