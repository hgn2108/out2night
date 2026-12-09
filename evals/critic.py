"""How well the critic catches a wrong stash item, and how often it rejects a right one.

    uv run python -m evals.critic             # every labeled event
    uv run python -m evals.critic --limit 5   # first five, for a quick run

For each labeled event: read the flyer, set the date, price and age rule to the
hand labels, then plant one error at a time (price, date, age rule). The critic
should pass the correct copy and flag each wrong one. Errors can only be caught
when the critic finds the listing, so catch rates count only those events, and an
age error only counts when the listing states an age rule.
"""

import argparse
import csv
import mimetypes
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from evals.extraction import FLYERS, LABELS, _num, _start, match
import tracing
from schemas import Event
from stash.critic import verify
from stash.intake import IntakeError, extract_events

FLIP_AGE = {"21_plus": "all_ages", "18_plus": "21_plus", "all_ages": "21_plus", "not_stated": "21_plus"}


def gold_events(labels_path: str, limit: int | None) -> list[Event]:
    """One event per label row, with the labeled date, price and age rule."""
    by_file = defaultdict(list)
    for row in csv.DictReader(open(labels_path)):
        if row["start"] and not row.get("city"):   # needs a date, and New York listings only
            by_file[row["file"]].append(row)
    events = []
    for file, labels in by_file.items():
        try:
            found = extract_events(image=(FLYERS / file).read_bytes(),
                                   mime_type=mimetypes.guess_type(file)[0] or "image/png",
                                   today=date.fromisoformat(labels[0]["today"]))
        except IntakeError:
            continue
        used = set()
        for label in labels:
            event = match(label, found, used)
            if event is None:
                continue
            used.add(event.id)
            events.append(event.model_copy(update={
                "start": _start(label), "price_min": _num(label["price_min"]),
                "price_max": _num(label["price_max"]), "age_rule": label["age_rule"],
                "verify_status": "unverified"}))
    return events[:limit] if limit else events


def variants(event: Event) -> dict[str, Event]:
    price = event.price_min or 0
    return {
        "correct": event,
        "wrong price": event.model_copy(update={"price_min": price + 40, "price_max": price + 40}),
        "wrong date": event.model_copy(update={"start": event.start + timedelta(days=3)}),
        "wrong age": event.model_copy(update={"age_rule": FLIP_AGE[event.age_rule]}),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int)
    parser.add_argument("--labels", default=str(LABELS))
    args = parser.parse_args()

    events = gold_events(args.labels, args.limit)
    jobs = [(e, kind, v) for e in events for kind, v in variants(e).items()]
    with ThreadPoolExecutor(max_workers=4) as pool:
        verdicts = list(pool.map(lambda job: verify(job[2]), jobs))

    results = defaultdict(dict)
    for (event, kind, _), v in zip(jobs, verdicts):
        results[event.id][kind] = v
    for event in events:
        r = results[event.id]
        print(f"{event.title[:40]:<42} " + "  ".join(f"{k}: {v.status}" for k, v in r.items()))

    found = [r for r in results.values() if r["correct"].status in ("confirmed", "conflict")]
    print(f"\n{len(events)} events, listing found for {len(found)}")
    if not found:
        return
    false_reject = sum(r["correct"].status == "conflict" for r in found)
    print(f"  rejected a correct item   {false_reject}/{len(found)}  {false_reject / len(found):.0%}  (lower is better)")
    for kind in ("wrong price", "wrong date", "wrong age"):
        # an error only counts as caught if the listing was found for that copy too
        seen = [r[kind] for r in found if r[kind].status in ("confirmed", "conflict")
                and (kind != "wrong age" or r["correct"].age_rule)]   # listing must state an age
        caught = sum(v.status == "conflict" for v in seen)
        if seen:
            print(f"  caught {kind:<17} {caught}/{len(seen)}  {caught / len(seen):.0%}")


if __name__ == "__main__":
    main()
    tracing.flush()
