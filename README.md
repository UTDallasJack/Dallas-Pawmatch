# 🐾 Dallas PawMatch — Agentic Foster Matching

Dallas PawMatch is a small, focused agentic AI application built to solve a real
business problem faced by every animal rescue organization: **manually
matching stray dogs with the right volunteers and foster families is slow,
error-prone, and unscalable.** Coordinators juggle spreadsheets, group chats,
and intake forms, and an estimated 20–40% of foster placements are returned
because of preventable mismatches (kids, other pets, allergies, energy level,
medical needs).

This implementation is built around three Dallas/Richardson-area rescues —
**Richardson Animal Shelter** (Richardson), **Take Me Home Pet Rescue**
(Plano), and **Operation Kindness** (Carrollton) — and a sample roster of
volunteers and fosters across those same neighborhoods.

Dallas PawMatch wraps Anthropic's **Claude** model in a tool-use agent loop. The
agent can search the dog and volunteer directories, score compatibility
against hard constraints (children, cats, allergies, fence height, escape
risk, medical/behavioral fostering), record recommendations, and draft
personalized outreach emails — all driven by a coordinator's natural-language
request.

The matchmaking workflow is built on **Human Animal Support Services
(HASS) Competitive Pet Placement** guidance — a credible, industry-standard
protocol used by progressive shelters across the U.S. The HASS playbook
shapes how Dallas PawMatch verifies gray areas in volunteer intake forms,
recommends the top-3 candidates (plus 2 backups), leads with positive
framing, and uses approved language for sensitive topics (medical needs,
fearful behaviors, leash skills, dog/cat compatibility). Source:
*Basic Matchmaking Process Improvements*, Human Animal Support Services /
Austin Pets Alive!

This is built for an individual class assignment that requires a working,
agentic application solving a real business problem.

---

## What's in the box

| File | Purpose |
|---|---|
| `app.py` | Streamlit dashboard (4 tabs: Agent chat, Dogs, Volunteers, Recorded matches) |
| `agent.py` | Claude tool-use agent loop + demo-mode fallback |
| `tools.py` | Eleven tools (HASS-aligned matchmaking + scoring + priority queue) |
| `data/dogs.json` | 12 sample dogs across 3 Dallas-area shelters with realistic intake notes |
| `data/volunteers.json` | 11 sample volunteers/fosters in Richardson, Plano, and Carrollton |
| `data/matches.json` | Created on first agent recommendation |
| `requirements.txt` | `streamlit`, `anthropic` |
| `.streamlit/config.toml` | Theme |

---

## How the agent works

Each coordinator request follows an agentic loop:

```
User request
   │
   ▼
Claude (system prompt + tools)
   │
   ▼  ── tool_call ──> list_dogs / list_volunteers / get_dog / get_volunteer
   │                   score_match / draft_outreach / record_match
   │  <── tool_result ──
   │
   ▼  (repeat until stop_reason ≠ tool_use)
Final recommendation with reasoning,
plus a recorded match for follow-up.
```

The agent is required by its system prompt to call `score_match` before
recommending any pairing, so hard constraints (e.g. "kids in household + dog
not safe with kids") become explicit blockers, not silent failures.

### The eleven tools

| Tool | What it does |
|---|---|
| `list_dogs` | Filter dogs by urgency / size; sort by `urgency`, `priority`, or `days` |
| `list_volunteers` | Filter volunteers by role / housing / willingness |
| `get_dog` / `get_volunteer` | Pull a full profile |
| `score_match` | Deterministic 0–100 score with hard blockers and human-readable reasons |
| `top_candidates` | **HASS protocol:** return the top 3 compatible dogs + 2 backups for a volunteer, with positive leads, reasons, and watch-outs separated |
| `clarifying_questions` | **HASS gray-area check:** generate conversational interview questions the coordinator should verify with the volunteer before recommending a dog |
| `pet_blurbs` | **HASS approved language:** return talking points for sensitive topics (medical, fearful behavior, leash skills, dog/cat compatibility, long-stay context) so coordinator-volunteer messaging stays consistent |
| `match_longest_stay` | Iterate dogs from longest-stay to shortest and return the first compatible match (used when a volunteer flags `open_to_longest_stay: true`) |
| `record_match` | Persist a recommended pairing for coordinator review |
| `draft_outreach` | Generate a starter email the coordinator edits before sending |

### The priority queue

Each dog has an automatically-computed priority score:

- **Critical urgency** (hospice, medical) → always top tier
- **Otherwise** → `days_in_care + (urgency_rank × 10)`

This means a Border Collie marked "low urgency" at intake will naturally
rise to the top of the queue if she's been waiting 38 days, because
kennel stress compounds. The Dogs tab in the UI shows colored priority
pills (TOP / HIGH / ELEVATED / STANDARD) and lets coordinators sort by
priority, days in care, or static urgency.

### The HASS top-3 protocol

When a coordinator asks "find a match for X," the agent now follows the
HASS Competitive Pet Placement workflow:

1. **Verify gray areas** in the volunteer's intake form (`clarifying_questions`)
2. **Identify the top 3** compatible candidates plus 2 backups (`top_candidates`)
3. **Lead with the positive** — every candidate description starts with what's
   wonderful about the dog before any caveats
4. **Use approved language** for medical, fearful, leash, and dog/cat topics
   (`pet_blurbs`) so messaging is consistent and never scary
5. **Surface long-stay dogs** prominently — long-stay candidates get a 🌱
   flag in the top-N output

This matches the HASS guidance that "*pet selection has a much higher
success rate when matchmaking is done in conversation, between two
humans*" — the agent's job is to give the coordinator a focused short list
plus the talking points to drive that conversation.

### The longest-stay matching flow

Each volunteer has an `open_to_longest_stay: bool` field — captured at
intake by asking *"Would you be open to taking the dog who has been
waiting at the shelter the longest?"* When the agent sees a yes, it
calls `match_longest_stay`, which iterates strictly longest-stay → shortest
(with critical-urgency dogs always considered first), scoring each
against the volunteer, and returns the first dog with no hard blockers.
The coordinator gets both the recommendation and the full attempt log
showing why earlier candidates were skipped.

`score_match` enforces realistic constraints, including:

- Kids in household ↔ dog not safe with kids ⇒ blocker
- Cats / other dogs in household ↔ dog not safe with them ⇒ blocker
- Allergies ↔ non-hypoallergenic breed ⇒ blocker
- Escape-artist dog ↔ fence < 6 ft ⇒ blocker
- Apartment ↔ large + very-high-energy dog ⇒ blocker
- Daily-medication dog ↔ volunteer not willing to medical-foster ⇒ blocker

Plus positive signals (size match, energy match, experience for difficult
dogs, hospice qualification, work-from-home for clingy dogs, etc.).

---

## Run locally

```bash
git clone <your repo>
cd pawmatch
pip install -r requirements.txt

# Demo mode (no API key — agent uses a scripted trace)
streamlit run app.py

# Live mode (real Claude tool-use loop)
export ANTHROPIC_API_KEY=sk-ant-...
streamlit run app.py
```

Open `http://localhost:8501`. Try one of the example prompts in the sidebar:

- *Find a hospice foster for Mochi.*
- *Match Tank with a behavioral foster.*
- *Who could foster Atlas the husky?*
- *Triage today's urgent intakes and propose matches.*

You'll see the agent's live trace — every tool call and result — in a
collapsible panel above the final recommendation.

---

## Deploy to Streamlit Community Cloud (free tier — extra credit)

1. Push this folder to a public GitHub repo.
2. Go to [share.streamlit.io](https://share.streamlit.io) and sign in with GitHub.
3. Click **New app**, point it at your repo, branch `main`, main file `app.py`.
4. In **Advanced settings → Secrets**, paste:
   ```toml
   ANTHROPIC_API_KEY = "sk-ant-..."
   ```
   Streamlit Cloud injects secrets as environment variables, so the agent
   will switch to live mode automatically.
5. Click **Deploy**. First boot takes ~2 minutes.

Your professor can test the live URL with no setup. If you'd rather not
share an API key, the app gracefully falls back to demo mode, which still
demonstrates the full agentic flow with real tool calls.

> **Heads up — `matches.json` is ephemeral on Streamlit Cloud.** The
> recorded-matches log is written to the container's local filesystem,
> which is reset on every redeploy or container restart. That's fine for a
> demo; in production you'd swap the JSON store for a real database
> (SQLite + a persistent volume, or Postgres). The `.gitignore` excludes
> `data/matches.json` so each deploy starts with a clean slate.

### Alternative deploy targets

- **Hugging Face Spaces** (Streamlit SDK): same `app.py`, set the secret in
  **Settings → Variables and secrets**.
- **Render** free web service: build `pip install -r requirements.txt`,
  start `streamlit run app.py --server.port=$PORT --server.address=0.0.0.0`.

---

## Tech stack

- **LLM:** Anthropic Claude (Sonnet) via the `anthropic` Python SDK
- **Agentic pattern:** tool-use loop with `stop_reason == "tool_use"` re-entry
- **UI:** Streamlit with custom CSS
- **Storage:** JSON files (drop-in replaceable with SQLite or a real DB)
- **Language:** Python 3.11+

---

## Why this is "agentic," not just an LLM call

A non-agentic version of this app would dump all 12 dogs and 10 volunteers
into the prompt and ask Claude to pick. That doesn't scale, doesn't handle
hard constraints reliably, and gives no audit trail.

Dallas PawMatch instead:

1. **Plans** — the agent decides which tool to call based on the request.
2. **Acts** — it calls real, deterministic tools (the scoring function is
   not LLM-generated; constraints are checked in code).
3. **Observes** — it reads structured results and decides the next step.
4. **Loops** — it keeps calling tools until it has enough information, then
   produces a final recommendation with citations to the dog and volunteer IDs.
5. **Persists** — it records the match so a human coordinator can follow up.

The result is faster matching, fewer returned fosters, and a clear audit
trail showing exactly why each pairing was recommended.

---

## Future work (out of scope for the assignment)

- Real intake form with validation (replace JSON with a database)
- SMS / email integration via Twilio + SendGrid
- Vector embeddings of behavioral notes for semantic matching
- A volunteer-facing app where applicants self-serve match suggestions
- Outcome tracking (returned fosters, successful adoptions) to retrain the
  scoring weights
