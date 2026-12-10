# Design

## User story
A
This app's target users are young adults living in big cities like NYC who want a way to discover and organize different events so they can coordinate plans with friend groups in the city. 

Some pain points we want this app to resolve:
* saved screenshots of events not organized/kept in one central place for the whole group to remember and consider
* group constraints: how to plan events that can accommodate everyone's age, location & time, budget, transit schedule, etc.
* not knowing what to do or getting decision paralysis from the plethora of options while trying to find out if they fit the group's interests and constraints

Our app plans to alleviate the above pain points with two modes:
1. find/: a mode to search for events with knobs for constraints
2. stash/: capture mode that can take a screenshot or link of an event and capture it for future planning

## Design
An agent is the right form factor to solve the problems mentioned above due to its ability to call on different tools to ingest data, get real time data, extract info and answer queries about that info, as well as planning/coordinating.

![Architecture](docs/architecture.svg)

* **Entry points**: chat page -> router. Stash & MCP clients would call the Stash lane

**Find**
* router picks the lane and constraints are extracted from the query
* sources searched simultaneously -> planner & guardrail remove events that don't fit
* agent from Project 1 adds dinner options, the critic checks listings
* write up plans

**Stash**
* screenshot/link ingested -> deduplicated, and saved as a structured event
* critic would check it later and food/transit options would be added before the group text is formulated

**READ/WRITE**
* READ: NYC Open Data, Google Search grounding, Routes, Places, user's own data in stash
* WRITE: user's stash and profile, Langfuse scores, text drafts and calendar files

**Design decisions**
* the critic is a separate agent with web search to be able to validate info ingested from screenshots or doublecheck logistical details, reviews.
* some checks are implemented as code since they need to be firm (e.g. age restrictions, dates)

## Evaluation
Based on our pain points, we have 2 main eval dimensions: correctness (of facts about events) and fit (whether the plan fits the whole group). This is judged using a mix of deterministic checks and LLM judge with a rubric and golden examples for group texts.

**Test cases**
* constructed from IG, Resy screenshots we saved and hand-labeled
* prompt-injection posts as guardrails, planted errors

**Results** 
* 93% of events have every field correct
* guarded against injections 5/5 times
* critic was able to catch the wrong price and date
* judge for group text: 39/40 first drafts passed, 40/40 after one redraft
* Find planner: 0/15 plans broke a hard rule (age, budget, date) across 5 group requests

**Online evals**: live traffic is scored in Langfuse (`critic_agrees`, `group_text_passed`, `intake_injection`)

## Token cost
Gemini 3.5 Flash: $1.50 / M input, $9 / M output (thinking billed as output). Langfuse tracked $4.65 over 367 calls on Dec 9, $4.22 of it eval runs.

| Task | Gemini calls | Cost (median) | Time (median) |
|---|---|---|---|
| Read a flyer | 1 | $0.021 | 7s |
| Check a listing (critic) | 2 | $0.014 | 15s |
| Group text + judge | 2 | $0.008 | 4s |
| Night plans, pairings | 0 (Maps APIs) | $0 | 1s |
| Find request | about 20 | about $0.13 | 35–80s |

Per active user per month (~20 flyers, 10 checks, 4 texts, 8 Find requests): about $1.60.

## Metrics
What we would track at scale:
1. Quality:
* corrections per field & source type (already in /stash/quality)
* critic disagreement rate
* injection flags
* group text judge pass rate

2. Usefulness
* % of saved events become a plan/approved group text
* % of plans that are empty (where the agent couldn't build a plan)

3. Speed & Cost
* cost/active user/day
* p50, p90 latency per route

4. Safety
* number of under-21 groups showing 21+ events
* made-up links, injection flags

## Risks
* We weren't sure info would be accurately detected from real screenshots which can be vague/noisy -> we implemented a lot of guardrails, rules to prevent possible failures and tested with hand-labeled screenshots -> 93% of events had all fields extracted correctly
* Some events are smaller/niche so we weren't sure whether the critic could find the official listing -> the critic is able to catch most event's basic info but could miss small parties only posted about on Instagram
* We were concerned about the speed of live search. At first, web search timed out and we had to adjust our wait, now a Find request still takes around 30-80s.

**Next Steps**
* guardrails against prompt injections are just rudimentary right now (regex), so more robust guardrails should be put in place to prevent possible injections/attacks from public posts
* there's no login/authentication yet, so anyone who knows a user's handle can just modify their data and have access to their plans
* Data in Firestore right now are also kept indefinitely, need a delete-account path
* TicketMaster didn't provide an API key in time. TicketMaster tool is set up and can be deployed once a key is set in place
* Logistical ambiguities:
  - posts with no years are inferred to be this year
  - transit times are estimated from Routes API and might not accurately reflect late night timing or day-off changes
