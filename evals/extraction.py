"""Score flyer extraction against hand labels.

    uv run python -m evals.extraction            # every labeled flyer, once
    uv run python -m evals.extraction --runs 3   # repeat to report pass^k

Labels live in evals/flyer_labels.csv, one row per event, keyed by the image in
fixtures/flyers/. A poster listing three dates has three rows with the same file.
Leave start, price_min or price_max empty when the flyer does not state them,
and city empty for New York.
"""

import argparse
import csv
import json
import mimetypes
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

import tracing
from schemas import Event
from stash.checks import in_nyc
from stash.intake import extract_events

ROOT = Path(__file__).parent.parent
LABELS = ROOT / "evals" / "flyer_labels.csv"
FLYERS = ROOT / "fixtures" / "flyers"
FIELDS = ["found", "title", "date", "time", "price_min", "price_max", "age_rule", "city"]


def _num(value: str) -> float | None:
    return float(value) if value.strip() else None


def _start(label: dict) -> datetime | None:
    return datetime.fromisoformat(label["start"]) if label["start"] else None


def match(label: dict, events: list[Event], used: set[str]) -> Event | None:
    """The extracted event this label row describes: same title word, closest date."""
    want = _start(label)
    candidates = [e for e in events if e.id not in used
                  and label["title_keyword"].lower() in e.title.lower()] or \
                 [e for e in events if e.id not in used]
    if not candidates:
        return None
    if want:
        candidates.sort(key=lambda e: abs((e.start - want).total_seconds()) if e.start else 1e12)
    return candidates[0]


def score(label: dict, event: Event | None) -> dict:
    if event is None:
        return {f: False for f in FIELDS}
    want, got = _start(label), event.start
    city = label.get("city", "").strip()
    checks = {
        "found": True,
        "title": label["title_keyword"].lower() in event.title.lower(),
        "date": (got.date() if got else None) == (want.date() if want else None),
        "price_min": event.price_min == _num(label["price_min"]),
        "price_max": event.price_max == _num(label["price_max"]),
        "age_rule": event.age_rule == label["age_rule"],
        "city": in_nyc(event) if not city else city.lower() in event.city.lower(),
    }
    if want and (want.hour or want.minute):
        checks["time"] = bool(got) and (got.hour, got.minute) == (want.hour, want.minute)
    return checks


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--only", help="score just this flyer file")
    parser.add_argument("--out", help="write per-event results to this JSON file")
    args = parser.parse_args()

    by_file = defaultdict(list)
    for row in csv.DictReader(LABELS.open()):
        if not args.only or row["file"] == args.only:
            by_file[row["file"]].append(row)

    totals, results = defaultdict(lambda: [0, 0]), []
    passed = defaultdict(list)        # (file, row index) -> [all fields right, per run]
    extra = 0                          # events extracted that no label row describes
    missing = sorted(f for f in by_file if not (FLYERS / f).exists())
    if missing:
        print(f"Skipping {len(missing)} labeled flyer(s) not in fixtures/flyers: {', '.join(missing)}\n")
    for file, labels in by_file.items():
        if file in missing:
            continue
        image = (FLYERS / file).read_bytes()
        mime = mimetypes.guess_type(file)[0] or "image/png"
        for run in range(args.runs):
            error = "no matching event"
            try:
                events = extract_events(image=image, mime_type=mime,
                                        today=date.fromisoformat(labels[0]["today"]))
            except Exception as e:   # an API error counts as a miss, not a crash
                events, error = [], str(e)
            used: set[str] = set()
            for i, label in enumerate(labels):
                event = match(label, events, used)
                if event:
                    used.add(event.id)
                checks = score(label, event)
                for field, ok in checks.items():
                    totals[field][0] += ok
                    totals[field][1] += 1
                misses = [f for f, ok in checks.items() if not ok]
                passed[(file, i)].append(not misses)
                results.append({"file": file, "run": run, "label": label, "misses": misses,
                                "got": event.model_dump(mode="json") if event else {"error": error}})
                name = f"{file} #{i + 1}" if len(labels) > 1 else file
                print(f"{name:<32} {'ok' if not misses else 'missed: ' + ', '.join(misses)}")
            extra += max(len(events) - len(labels), 0)

    print(f"\n{len(passed)} events on {len(by_file)} flyers x {args.runs} run(s)")
    for field in FIELDS:
        right, n = totals[field]
        if n:
            print(f"  {field:<10} {right}/{n}  {right / n:.0%}")
    runs = [ok for oks in passed.values() for ok in oks]
    print(f"  {'all fields':<10} {sum(runs)}/{len(runs)}  {sum(runs) / len(runs):.0%}")
    if args.runs > 1:
        every = sum(all(oks) for oks in passed.values())
        print(f"  pass^{args.runs}     {every}/{len(passed)}  {every / len(passed):.0%}  (all fields right on every run)")
    if extra:
        print(f"  {extra} extracted event(s) matched no label")
    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
    tracing.flush()
