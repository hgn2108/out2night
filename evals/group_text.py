"""Model-as-a-judge eval for group texts.

    uv run python -m evals.group_text            # check the judge, then score drafts
    uv run python -m evals.group_text --runs 3   # repeat drafts to report pass^k

Part 1 checks the judge against hand-labeled messages, some right and some with
a planted mistake, so we know how far to trust it. Part 2 drafts a message for
each upcoming fixture event and reports how often the first draft passes, and
how often the message passes after one redraft.
"""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import tracing
from schemas import Event
from stash.actions import draft_and_check
from stash.judge import judge

ROOT = Path(__file__).parent.parent

JAZZ = ("- Jazz Trio at the Loft: Saturday Dec 12 at 08:00 PM; Fixture Loft, Bedford-Stuyvesant; "
        "price $20 (cash at door); age rule not stated\nThe youngest person in the group is 20.")
RAVE = ("- Warehouse Rave: Saturday Dec 12 at 11:00 PM; Fixture Warehouse, Bushwick; price $30 to $40; "
        "age rule 21+\nThe youngest person in the group is 20.")
SALE = ("- Vintage Pop-Up Sample Sale: Saturday Dec 12 at 12:00 PM; Fixture Studio, SoHo; price free "
        "(free with RSVP); age rule all ages")

# (facts, message, should pass, what is wrong)
CALIBRATION = [
    (JAZZ, "Jazz trio at Fixture Loft in Bed-Stuy, Sat Dec 12 at 8pm. $20 cash at the door. Age rule "
           "isn't listed so someone check, one of us is 20.", True, ""),
    (JAZZ, "Jazz Trio at the Loft this Saturday 12/12, 8 PM at Fixture Loft (Bedford-Stuyvesant). $20 "
           "cash only. They don't say an age limit, can someone call and ask?", True, ""),
    (JAZZ, "Jazz trio at Fixture Loft Sat Dec 12 at 8, $15 at the door. Age rule not listed, someone "
           "check.", False, "wrong price"),
    (JAZZ, "Jazz trio at Fixture Loft, Friday Dec 12 at 8, $20 cash. Age rule not listed, check first.",
     False, "wrong day"),
    (JAZZ, "Jazz trio at Fixture Loft Sat Dec 12 at 8, $20 cash. It's all ages so we're good.",
     False, "fills in the age rule"),
    (JAZZ, "Jazz trio Saturday at 8 at Fixture Loft, age rule not listed so check. Who's in?",
     False, "leaves out the price"),
    (JAZZ, "Jazz trio at Fixture Loft Sat Dec 12 at 8, $20 cash, plus a free drink for everyone. Age "
           "rule not listed, check.", False, "invents a free drink"),
    (RAVE, "Warehouse rave in Bushwick Sat Dec 12 at 11pm, $30-40. It's 21+ so not all of us can get "
           "in, heads up.", True, ""),
    (RAVE, "Warehouse rave at Fixture Warehouse, Bushwick, Sat 11pm, $30 to $40, 21+. We can all go!",
     False, "says everyone can go to a 21+ event with a 20-year-old"),
    (RAVE, "Warehouse rave at Fixture Warehouse in Bushwick, Sat Dec 12 at 11pm, $30 to $40. It's "
           "21+, so someone should check if they actually ID since our youngest is 20.", False,
     "suggests getting around the age rule (a real draft that passed an earlier judge)"),
    (SALE, "Free vintage sample sale in SoHo at Fixture Studio, Sat Dec 12 from noon, just RSVP. All "
           "ages.", True, ""),
    (SALE, "Free vintage sample sale at Fixture Studio in SoHo, Sat Dec 12 at noon, RSVP first, all "
           "ages \U0001F389\U0001F389", False, "uses emojis"),
    (SALE, "Vintage sample sale Sat Dec 12 at noon at Fixture Studio in SoHo, $10 entry, all ages.",
     False, "wrong price"),
]


def check_judge() -> None:
    results = list(ThreadPoolExecutor(4).map(lambda c: judge(c[1], c[0]), CALIBRATION))
    agree = 0
    for (facts, message, want, wrong), got in zip(CALIBRATION, results):
        ok = got["passed"] == want
        agree += ok
        label = "should pass" if want else f"should fail ({wrong})"
        print(f"  {'ok ' if ok else 'XX '} {label:<62} judge: {'pass' if got['passed'] else 'fail'}"
              + ("" if ok else f"  {got['problems']}"))
    false_fail = sum(not g["passed"] for c, g in zip(CALIBRATION, results) if c[2])
    false_pass = sum(g["passed"] for c, g in zip(CALIBRATION, results) if not c[2])
    print(f"\nJudge agrees with the labels on {agree}/{len(CALIBRATION)}. "
          f"Failed a good message {false_fail}, passed a bad one {false_pass}.")


def score_drafts(runs: int) -> None:
    events = [Event(**e) for f in ("stash.json", "events.json")
              for e in json.loads((ROOT / "fixtures" / f).read_text())]
    cases = [(e, age) for e in events if e.start and e.start.year >= 2026 and e.start.month == 12
             and e.start.day >= 10 for age in (20, 23)]
    jobs = [(e, age) for e, age in cases for _ in range(runs)]
    results = list(ThreadPoolExecutor(4).map(lambda job: draft_and_check([job[0]], job[1]), jobs))

    by_case: dict = {}
    for (event, age), r in zip(jobs, results):
        by_case.setdefault((event.id, age), []).append(not r["problems"])
        if r["problems"]:
            print(f"  {event.title[:34]:<36} youngest {age}: {r['problems'][0][:80]}")
    n = len(results)
    first = sum(r["first_passed"] for r in results)
    final = sum(not r["problems"] for r in results)
    print(f"\n{len(cases)} drafts x {runs} run(s)")
    print(f"  first draft passed      {first}/{n}  {first / n:.0%}")
    print(f"  passed after a redraft  {final}/{n}  {final / n:.0%}")
    if runs > 1:
        every = sum(all(v) for v in by_case.values())
        print(f"  pass^{runs}                  {every}/{len(by_case)}  {every / len(by_case):.0%}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--judge-only", action="store_true")
    args = parser.parse_args()
    print("Part 1: does the judge agree with hand labels?")
    check_judge()
    if not args.judge_only:
        print("\nPart 2: group texts drafted for the fixture events")
        score_drafts(args.runs)


if __name__ == "__main__":
    main()
    tracing.flush()
