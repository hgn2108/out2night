# Out Tonight NYC

An agent that plans a night out in New York for young adults. It has two ways in:

- **Find**: ask it for events, filtered by price and age rules (18+, 21+) for everyone in your group.
- **Stash**: share a screenshot, flyer or link of something you saved, and it turns it into an event it can plan around.

Deployed agent: https://out2night-343981342907.us-east1.run.app

## Builds on Project 1

This project starts from [NYC Food Hunter](https://github.com/gsr2149/NYC-Food-Agent), imported unchanged in the first commit. Everything after that commit is new for the capstone. The Project 1 files are `agent.py`, `tools.py`, `app.py` and `static/`.

## Tasks to try

TODO: three tasks, each with exact steps and what you should see.

## Concepts and where they live

TODO: one row per concept that works on the deployed app.

| Concept | Group | File |
|---|---|---|

## Layout

| Path | What | Owner |
|---|---|---|
| `schemas.py` | Shared models: Event, Constraints, Itinerary, Verdict | both |
| `find/` | Event search, fan-out, planner, guardrail | Person A |
| `stash/` | Screenshot and link intake, stash store, critic | Person B |
| `fixtures/` | Sample events, stash items and flyers for building and evals | both |

## Run locally

```bash
uv sync
cp .env.example .env
uv run uvicorn app:app --port 8080
```
