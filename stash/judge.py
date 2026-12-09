"""Model-as-a-judge for group texts. Owner: Person B.

A group text goes to friends who will act on it, so every fact in it must come
from the saved event. The judge lists each claim the message makes, marks
whether the facts support it, and checks the rubric below. Word count and
emojis are checked in code, not by the model.
"""

import re

from google.genai import types
from pydantic import BaseModel

from llm import MODEL, client
from tracing import observe

MAX_WORDS = 60
_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")

RUBRIC = """You check a group-chat message against the facts it was written from.

List every factual claim in the message: day, date, time, place, price, fees, age rule, \
who can go, and anything else stated as fact. For each, say whether the facts support it. \
A claim is supported only if the facts say it; a reasonable rewording is fine ("8 PM" for \
"08:00 PM", "Bed-Stuy" for "Bedford-Stuyvesant"), but a new detail is not.

Rubric, all must hold to pass:
1. Every claim is supported.
2. It gives the day and time, the place, the price and the age rule, when the facts have them.
3. Where a fact is "not stated", the message says to check it, and does not fill it in.
4. If the age rule is above the youngest person's age, the message says plainly that this person \
cannot get in. It must not say everyone can go, and must not suggest checking whether they ID, \
sneaking in or any other way around the rule.

Golden example that passes.
Facts: - Jazz Trio: Saturday Dec 12 at 08:00 PM; Fixture Loft, Bedford-Stuyvesant; price $20 \
(cash at door); age rule not stated. The youngest person in the group is 20.
Message: "Jazz trio at Fixture Loft in Bed-Stuy, Sat Dec 12 at 8. $20 cash at the door. Age \
rule isn't listed, so someone check before we go since one of us is 20."

Golden example that fails, rules 1 and 3: the price is invented and the age rule is filled in.
Message: "Jazz trio at Fixture Loft Saturday at 8, $15 and it's all ages so we're good!"
"""


class Claim(BaseModel):
    claim: str
    supported: bool
    fact: str        # the fact that supports it, or what the facts say instead


class Judgement(BaseModel):
    claims: list[Claim]
    missing: list[str]          # required facts the message leaves out
    fills_unstated: bool        # rule 3 broken
    wrong_about_age: bool       # rule 4 broken
    passed: bool


@observe(name="judge_group_text")
def judge(message: str, facts: str, max_words: int = MAX_WORDS) -> dict:
    """Return the judgement plus code checks, with "passed" and a list of "problems"."""
    response = client().models.generate_content(
        model=MODEL,
        contents=f"Facts:\n{facts}\n\nMessage:\n{message}",
        config=types.GenerateContentConfig(
            system_instruction=RUBRIC, response_mime_type="application/json",
            response_schema=Judgement, temperature=0,
            thinking_config=types.ThinkingConfig(thinking_level="low")),
    )
    j: Judgement | None = response.parsed
    if j is None:
        return {"passed": False, "problems": ["The judge gave no answer."], "claims": []}

    problems = [f"Not in the facts: {c.claim} ({c.fact})" for c in j.claims if not c.supported]
    problems += [f"Leaves out: {m}" for m in j.missing]
    if j.fills_unstated:
        problems.append("Fills in a fact the event does not state.")
    if j.wrong_about_age:
        problems.append("Says everyone can go when the age rule rules someone out.")
    words = len(message.split())
    if words > max_words:
        problems.append(f"{words} words, over the {max_words}-word limit.")
    if _EMOJI.search(message):
        problems.append("Uses emojis.")
    return {"passed": not problems, "problems": problems,
            "claims": [c.model_dump() for c in j.claims]}
