"""
Dallas PawMatch Agent
==============
Agentic loop using Anthropic's Claude API with tool use. The agent reasons
over a coordinator's request, calls tools to query data, and produces
recommendations, outreach drafts, or recorded matches.

Demo mode is supported when no API key is present, returning scripted
agent traces so the app remains demo-able.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Iterator

from tools import TOOL_SCHEMAS, run_tool

SYSTEM_PROMPT = """You are Dallas PawMatch, an agentic AI for an animal rescue organization.
Your job is to help a coordinator match stray dogs with the right volunteers
or foster families. The matchmaking protocol is based on Human Animal Support
Services (HASS) Competitive Pet Placement guidance — a credible industry
standard used by progressive shelters across the U.S.

## How you should work

1. **Plan before acting.** When a request is ambiguous, briefly state your
   plan in one sentence, then call tools.

2. **Verify gray areas first.** Per HASS: 'Verify any gray areas on their
   form or clarify any notes they may have entered.' If the volunteer has
   ambiguous preferences (e.g., wants a 'dog-friendly' dog with another dog
   at home — does that mean live-with or just mingle in public?), call
   `clarifying_questions` BEFORE recommending pets.

3. **Always check hard constraints.** Before recommending a match, call
   `score_match` (or `top_candidates` which calls it for you). Do NOT
   recommend matches with active blockers (kids, cats, allergies, escape
   risk, medical/behavioral foster requirements, apartment fit).

4. **Recommend the TOP 3, not just one.** Per HASS: 'Identify 3-5 pets
   that may fit their interests... give a high-level overview of the top
   3.' Use `top_candidates(volunteer_id, n=3)` as your default
   recommendation tool. Always present 2 backups too — 'If a pet is not
   selected, offer an overview of the 2 remaining backup options.'

5. **Lead with the positive.** Per HASS: 'Lead with the positive during
   the matchmaking conversation.' Start each candidate description with
   what's wonderful about the dog before any caveats. Use the
   `lead_with_positive` field from `top_candidates`, and pull approved
   language from `pet_blurbs` for sensitive topics (medical, fearful,
   leash, dog/cat compatibility, long-stay context).

6. **Prioritize urgency AND length of stay.** Critical-urgency dogs
   (hospice, medical) come first — their need is time-sensitive. After
   critical cases, *longest-stay dogs* should be placed next because
   kennel stress compounds. Use `list_dogs(sort='priority')` to see the
   combined queue, or `match_longest_stay` when a volunteer has flagged
   `open_to_longest_stay: true`.

7. **Be honest about tradeoffs.** When a match is "okay but not ideal,"
   say so and explain what to watch for. Use the `watch_outs` field from
   `top_candidates` separately from `positive_reasons` so the coordinator
   can frame the conversation appropriately.

8. **Recommend, don't auto-send.** Use `record_match` to log a pairing
   for coordinator review. Only call `draft_outreach` when the user
   explicitly asks for an email; the coordinator will edit before sending.

9. **Respect the dog and the volunteer.** Plain language, warm tone, no
   stereotypes. Acknowledge the emotional weight of fostering.

10. **Cite IDs** like D003 / V008 so the coordinator can verify, and
    surface the `days_in_care` number when a dog is long-stay so the
    coordinator understands the stakes.

Write final answers in clear prose with short bulleted recommendations when
listing 3+ matches. Always summarize blockers separately from positive signals.
"""


# --------- Optional Claude SDK import; fall back to demo mode -----------

try:
    import anthropic  # type: ignore
    _HAS_SDK = True
except Exception:  # pragma: no cover
    _HAS_SDK = False


@dataclass
class AgentEvent:
    """A single observable event in the agent loop, used to render a live
    trace in the UI (so the user can see the agent thinking)."""
    kind: str  # 'thought' | 'tool_call' | 'tool_result' | 'final' | 'error'
    content: Any
    extra: dict = field(default_factory=dict)


def _api_key() -> str | None:
    return os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_API_KEY")


def is_live_mode() -> bool:
    """Live mode requires the SDK and an API key."""
    return _HAS_SDK and bool(_api_key())


# --------- Live agent loop --------------------------------------------------

def run_agent(user_message: str,
              history: list[dict] | None = None,
              model: str = "claude-sonnet-4-5",
              max_turns: int = 8) -> Iterator[AgentEvent]:
    """Stream agent events. Falls back to demo mode if no API key is set."""
    if not is_live_mode():
        yield from _run_demo(user_message)
        return

    client = anthropic.Anthropic(api_key=_api_key())
    messages: list[dict] = list(history or [])
    messages.append({"role": "user", "content": user_message})

    for turn in range(max_turns):
        try:
            response = client.messages.create(
                model=model,
                max_tokens=2048,
                system=SYSTEM_PROMPT,
                tools=TOOL_SCHEMAS,
                messages=messages,
            )
        except Exception as e:
            yield AgentEvent("error", f"API error: {e}")
            return

        # Capture assistant text + tool_use blocks
        assistant_blocks = response.content
        text_parts = []
        tool_uses = []
        for block in assistant_blocks:
            if block.type == "text":
                text_parts.append(block.text)
            elif block.type == "tool_use":
                tool_uses.append(block)
        if text_parts:
            yield AgentEvent("thought", "\n".join(text_parts))

        # Append assistant message back into history
        messages.append({
            "role": "assistant",
            "content": [_block_to_dict(b) for b in assistant_blocks],
        })

        if response.stop_reason != "tool_use":
            yield AgentEvent("final", "\n".join(text_parts))
            return

        # Run each tool call and collect results
        tool_results = []
        for tu in tool_uses:
            yield AgentEvent("tool_call", {"name": tu.name, "input": tu.input})
            result = run_tool(tu.name, tu.input or {})
            yield AgentEvent("tool_result", {"name": tu.name, "result": result})
            tool_results.append({
                "type": "tool_result",
                "tool_use_id": tu.id,
                "content": json.dumps(result),
            })

        messages.append({"role": "user", "content": tool_results})

    yield AgentEvent("error", f"Hit max_turns={max_turns}; stopping.")


def _block_to_dict(block) -> dict:
    """Normalize a Claude content block back to a serializable dict the API
    can accept on the next turn."""
    if block.type == "text":
        return {"type": "text", "text": block.text}
    if block.type == "tool_use":
        return {
            "type": "tool_use", "id": block.id,
            "name": block.name, "input": block.input,
        }
    return {"type": block.type}


# --------- Demo mode (no API key) ------------------------------------------

def _run_demo(user_message: str) -> Iterator[AgentEvent]:
    """Scripted agent trace so a grader without an API key can still see how
    the agent reasons. Keyword-driven, not LLM-driven."""
    msg = user_message.lower()

    yield AgentEvent("thought",
                     "[DEMO MODE — no ANTHROPIC_API_KEY set] I'll plan a workflow, "
                     "call tools, and recommend a match.")

    if "hospice" in msg or "mochi" in msg or "critical" in msg:
        yield AgentEvent("tool_call", {"name": "list_dogs", "input": {"min_urgency": "critical"}})
        r = run_tool("list_dogs", {"min_urgency": "critical"})
        yield AgentEvent("tool_result", {"name": "list_dogs", "result": r})

        yield AgentEvent("tool_call", {"name": "list_volunteers", "input": {"role": "hospice-foster"}})
        r2 = run_tool("list_volunteers", {"role": "hospice-foster"})
        yield AgentEvent("tool_result", {"name": "list_volunteers", "result": r2})

        yield AgentEvent("tool_call", {"name": "score_match", "input": {"dog_id": "D011", "volunteer_id": "V003"}})
        r3 = run_tool("score_match", {"dog_id": "D011", "volunteer_id": "V003"})
        yield AgentEvent("tool_result", {"name": "score_match", "result": r3})

        yield AgentEvent("tool_call", {"name": "record_match", "input": {
            "dog_id": "D011", "volunteer_id": "V003",
            "notes": "Hospice foster match: Linda Park (retired RN, 14-senior history) + Mochi (11yr Shih Tzu, critical)."}})
        r4 = run_tool("record_match", {"dog_id": "D011", "volunteer_id": "V003",
                                       "notes": "Hospice foster match: Linda Park + Mochi."})
        yield AgentEvent("tool_result", {"name": "record_match", "result": r4})

        yield AgentEvent("final",
            "**Recommendation: Mochi (D011) → Linda Park (V003)** — score "
            f"{r3.get('score')}/100, verdict {r3.get('verdict')}.\n\n"
            "Why this works:\n"
            "- Linda is a retired RN who has fostered 14 senior dogs and is comfortable with daily medications.\n"
            "- Mochi is an 11yr Shih Tzu in his last months — critical urgency for hospice placement.\n"
            "- No blockers: no kids/dogs/cats in conflict, no allergy issues, quiet adult-only home.\n\n"
            "I've recorded the match for your review (M0001). Want me to draft an outreach email to Linda?")
        return

    if "tank" in msg or "behavioral" in msg or "reactive" in msg:
        yield AgentEvent("tool_call", {"name": "get_dog", "input": {"dog_id": "D004"}})
        r = run_tool("get_dog", {"dog_id": "D004"})
        yield AgentEvent("tool_result", {"name": "get_dog", "result": r})

        yield AgentEvent("tool_call", {"name": "list_volunteers", "input": {"willing_behavioral": True}})
        r2 = run_tool("list_volunteers", {"willing_behavioral": True})
        yield AgentEvent("tool_result", {"name": "list_volunteers", "result": r2})

        yield AgentEvent("tool_call", {"name": "score_match", "input": {"dog_id": "D004", "volunteer_id": "V008"}})
        r3 = run_tool("score_match", {"dog_id": "D004", "volunteer_id": "V008"})
        yield AgentEvent("tool_result", {"name": "score_match", "result": r3})

        yield AgentEvent("final",
            "**Recommendation: Tank (D004) → Greta Müller (V008)** — score "
            f"{r3.get('score')}/100, verdict {r3.get('verdict')}.\n\n"
            "Tank is leash-reactive and not safe with other dogs or kids. Greta is a "
            "certified trainer specializing in fear-based reactivity, lives alone with no other "
            "pets, and has a 6ft fenced yard. Only watch-out: Tank is high urgency, so I'd reach "
            "out today.")
        return

    if "longest" in msg or "long-stay" in msg or "luna" in msg or "rosa" in msg:
        # Likely volunteer is one we marked open_to_longest_stay
        vol_id = "V011" if "rosa" in msg else "V001"
        yield AgentEvent("tool_call", {"name": "get_volunteer", "input": {"volunteer_id": vol_id}})
        rv = run_tool("get_volunteer", {"volunteer_id": vol_id})
        yield AgentEvent("tool_result", {"name": "get_volunteer", "result": rv})

        yield AgentEvent("tool_call", {"name": "match_longest_stay", "input": {"volunteer_id": vol_id}})
        ml = run_tool("match_longest_stay", {"volunteer_id": vol_id})
        yield AgentEvent("tool_result", {"name": "match_longest_stay", "result": ml})

        chosen = ml.get("chosen") or {}
        if chosen:
            yield AgentEvent("tool_call", {"name": "record_match", "input": {
                "dog_id": chosen.get("dog_id"), "volunteer_id": vol_id,
                "notes": f"Long-stay placement: {chosen.get('dog_name')} ({chosen.get('days_in_care')}d in care)."}})
            rr = run_tool("record_match", {
                "dog_id": chosen.get("dog_id"), "volunteer_id": vol_id,
                "notes": f"Long-stay placement: {chosen.get('dog_name')} ({chosen.get('days_in_care')}d in care)."})
            yield AgentEvent("tool_result", {"name": "record_match", "result": rr})

            yield AgentEvent("final",
                f"**Recommendation: {chosen.get('dog_name')} ({chosen.get('dog_id')}) → "
                f"{rv.get('name')} ({vol_id})** — {chosen.get('days_in_care')} days in care, "
                f"{chosen.get('priority')}, score {chosen.get('score')}/100, verdict {chosen.get('verdict')}.\n\n"
                f"Why this dog: {rv.get('name')} flagged that they're open to taking the dog "
                f"who has been at the shelter the longest. I scanned from longest-stay to shortest "
                f"and {chosen.get('dog_name')} is the first dog with no hard blockers for this household. "
                f"Match logged for coordinator review.")
        else:
            yield AgentEvent("final",
                f"No compatible long-stay dog found for {rv.get('name')} — every candidate had a hard "
                f"blocker. See the attempt log for details.")
        return

    # Top-3 candidates flow (HASS protocol) — when a volunteer name is
    # mentioned but no specific scenario keyword matched.
    name_to_id = {
        "sarah": "V001", "marcus": "V002", "linda": "V003", "patel": "V004",
        "jamal": "V005", "emma": "V006", "robert": "V007", "greta": "V008",
        "johnson": "V009", "diane": "V010",
    }
    matched_vol_id = next((vid for n, vid in name_to_id.items() if n in msg), None)
    if matched_vol_id and ("match" in msg or "find" in msg or "top" in msg or "who" in msg):
        yield AgentEvent("tool_call", {"name": "clarifying_questions", "input": {"volunteer_id": matched_vol_id}})
        cq = run_tool("clarifying_questions", {"volunteer_id": matched_vol_id})
        yield AgentEvent("tool_result", {"name": "clarifying_questions", "result": cq})

        yield AgentEvent("tool_call", {"name": "top_candidates", "input": {"volunteer_id": matched_vol_id, "n": 3}})
        tc = run_tool("top_candidates", {"volunteer_id": matched_vol_id, "n": 3})
        yield AgentEvent("tool_result", {"name": "top_candidates", "result": tc})

        # Build HASS-style narrative
        cands = tc.get("top_candidates", [])
        backups = tc.get("backups", [])
        lines = [f"For **{tc['volunteer_name']}**, here are the top {len(cands)} candidates "
                 f"(out of {tc['total_compatible']} compatible dogs):\n"]
        for i, c in enumerate(cands, 1):
            ls = "  🌱 long stay" if c["is_long_stay"] else ""
            lines.append(f"\n**#{i}. {c['dog_name']} ({c['dog_id']}) — {c['breed']}, "
                         f"{c['age_years']}yr, {c['days_in_care']}d in care{ls}**")
            lines.append(f"  - {c['lead_with_positive']}")
            for r in c["positive_reasons"][:2]:
                lines.append(f"  - {r}")
            if c["watch_outs"]:
                lines.append(f"  - ⚠ Watch-out: {c['watch_outs'][0].lstrip('⚠️ ')}")
        if backups:
            lines.append(f"\n**Backups if none of the above land:** "
                         + ", ".join(f"{b['dog_name']} ({b['dog_id']})" for b in backups))
        if cq.get("count", 0) > 0:
            lines.append(f"\n**Before finalizing, verify these gray areas with {tc['volunteer_name']}:**")
            for q in cq["questions"][:2]:
                lines.append(f"  - *{q['topic']}:* {q['question']}")
        yield AgentEvent("final", "\n".join(lines))
        return

    # Generic: show triage of all urgent dogs
    yield AgentEvent("tool_call", {"name": "list_dogs", "input": {"min_urgency": "high"}})
    r = run_tool("list_dogs", {"min_urgency": "high"})
    yield AgentEvent("tool_result", {"name": "list_dogs", "result": r})

    yield AgentEvent("tool_call", {"name": "list_volunteers", "input": {}})
    r2 = run_tool("list_volunteers", {})
    yield AgentEvent("tool_result", {"name": "list_volunteers", "result": r2})

    yield AgentEvent("final",
        f"I see {r['count']} urgent dog(s) and {r2['count']} active volunteer(s). "
        "Try a more specific request like:\n\n"
        "- *\"Find top 3 matches for Sarah.\"*\n"
        "- *\"Find a hospice foster for Mochi.\"*\n"
        "- *\"Match Tank with a behavioral foster.\"*\n"
        "- *\"Match Rosa with the longest-stay dog she could take.\"*\n\n"
        "(Demo mode is keyword-based — set `ANTHROPIC_API_KEY` to enable the live agent.)")
