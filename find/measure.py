"""Latency and token cost of the Find lane, for DESIGN.md. Owner: Person A.

    uv run python -m find.measure

Runs each prompt below through the same code path as /chat (live sources,
critic, dinner agent, writer) and prints how long it took and how many Gemini
tokens it used: input, output and thinking, added up over every call.
"""

import sys
import time
from collections import Counter

from dotenv import load_dotenv

load_dotenv()

from google.genai import models  # noqa: E402

PROMPTS = [
    "21+ comedy in Brooklyn under $30 this Friday",
    "4 of us, one is 20, $40 each, Saturday",
    "free things to do friday night for 3 of us, youngest is 19",
]

usage: Counter = Counter()
_original = models.Models.generate_content


def _counting(self, *args, **kwargs):
    response = _original(self, *args, **kwargs)
    meta = response.usage_metadata
    if meta:
        usage["calls"] += 1
        usage["input"] += meta.prompt_token_count or 0
        usage["output"] += meta.candidates_token_count or 0
        usage["thinking"] += meta.thoughts_token_count or 0
    return response


models.Models.generate_content = _counting       # every Gemini call, from any thread


def main(prompts: list[str]) -> None:
    import app

    for prompt in prompts:
        usage.clear()
        start = time.monotonic()
        route = app.route(prompt)
        _, data = app.handle(route, prompt, "measure")
        seconds = time.monotonic() - start
        plans = data.get("itineraries", [])
        print(f"{prompt!r}")
        print(f"  {seconds:.1f}s, {len(plans)} plans, {usage['calls']} Gemini calls, "
              f"tokens: {usage['input']} in, {usage['output']} out, {usage['thinking']} thinking")
        print(f"  sources: {data.get('sources')}")
        for line in data.get("removed", [])[:12]:
            print(f"  removed: {line}")
        print()


if __name__ == "__main__":
    main(sys.argv[1:] or PROMPTS)