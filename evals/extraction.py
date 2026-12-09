"""Score flyer extraction against hand labels.

    uv run python -m evals.extraction            # all labeled flyers
    uv run python -m evals.extraction --runs 3   # repeat to measure consistency

Labels live in evals/flyer_labels.csv, one row per image in fixtures/flyers/.
Leave start, price_min or price_max empty when the flyer does not state them.
"""

import argparse
import csv
import json
import mimetypes
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from stash.intake import IntakeError, extract_event

ROOT = Path(__file__).parent.parent
LABELS = ROOT / "evals" / "flyer_labels.csv"
FLYERS = ROOT / "fixtures" / "flyers"
FIELDS = ["title", "date", "time", "price_min", "price_max", "age_rule"]


def _num(value: str) -> float | None:
    return float(value) if value.strip() else None


def score(label: dict, event) -> dict:
    want_start = datetime.fromisoformat(label["start"]) if label["start"] else None
    got = event.start
    checks = {
        "title": label["title_keyword"].lower() in event.title.lower(),
        "date": (got.date() if got else None) == (want_start.date() if want_start else None),
        "price_min": event.price_min == _num(label["price_min"]),
        "price_max": event.price_max == _num(label["price_max"]),
        "age_rule": event.age_rule == label["age_rule"],
    }
    if want_start and (want_start.hour or want_start.minute):
        checks["time"] = bool(got) and (got.hour, got.minute) == (want_start.hour, want_start.minute)
    return checks


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--out", help="write per-flyer results to this JSON file")
    args = parser.parse_args()

    rows = list(csv.DictReader(LABELS.open()))
    totals, results = defaultdict(lambda: [0, 0]), []
    for row in rows:
        image = (FLYERS / row["file"]).read_bytes()
        mime = mimetypes.guess_type(row["file"])[0] or "image/png"
        for run in range(args.runs):
            try:
                event = extract_event(image=image, mime_type=mime, today=date.fromisoformat(row["today"]))
                checks = score(row, event)
                got = event.model_dump(mode="json")
            except IntakeError as e:
                checks, got = {f: False for f in FIELDS}, {"error": str(e)}
            for field, ok in checks.items():
                totals[field][0] += ok
                totals[field][1] += 1
            misses = [f for f, ok in checks.items() if not ok]
            results.append({"file": row["file"], "run": run, "misses": misses, "got": got})
            print(f"{row['file']:<28} {'ok' if not misses else 'missed: ' + ', '.join(misses)}")

    print(f"\n{len(rows)} flyers x {args.runs} run(s)")
    for field in FIELDS:
        right, n = totals[field]
        if n:
            print(f"  {field:<10} {right}/{n}  {right / n:.0%}")
    all_right = sum(not r["misses"] for r in results)
    print(f"  {'all fields':<10} {all_right}/{len(results)}  {all_right / len(results):.0%}")
    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
