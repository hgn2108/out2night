"""Run each event source once and print what it returned. Owner: Person A.

    uv run python -m find.check_sources
    uv run python -m find.check_sources "comedy this Friday"

Shows, for every source: the status, how many events it found, and the first
few, so a failing source shows its real error instead of a quiet fallback.
"""

import sys
import time

from dotenv import load_dotenv

load_dotenv()

from find.constraints import parse_constraints  # noqa: E402
from find.search import SOURCES, _keyword, describe_error  # noqa: E402
from find.sources import SourceSkipped  # noqa: E402


def main(query: str) -> None:
    c, _ = parse_constraints(query)
    keyword = _keyword(query)
    print(f"Request: {query!r}  keyword: {keyword!r}")
    print(f"Window:  {c.window_start} to {c.window_end}\n")
    for name, (fetch, to_event) in SOURCES.items():
        t = time.monotonic()
        try:
            raw = fetch(query, keyword, c)
        except SourceSkipped as e:
            print(f"{name:14} skipped: {e}\n")
            continue
        except Exception as e:
            print(f"{name:14} ERROR after {time.monotonic() - t:.1f}s: {describe_error(e)}\n")
            continue
        events = [ev for ev in (to_event(r) for r in raw) if ev]
        print(f"{name:14} ok in {time.monotonic() - t:.1f}s: {len(raw)} raw rows, {len(events)} events")
        if raw and not events:
            print(f"{'':14} first raw row (nothing could be read from it): {str(raw[0])[:300]}")
        for ev in events[:12]:
            price = "?" if ev.price_min is None else f"${ev.price_min:g}"
            print(f"{'':14} - {ev.start:%a %b %d %-I:%M%p}  {ev.title[:50]}  [{ev.age_rule}]  "
                  f"{ev.borough or 'no borough'}  {price}  {ev.category or 'no category'}")


if __name__ == "__main__":
    main(" ".join(sys.argv[1:]) or "things to do this Saturday")