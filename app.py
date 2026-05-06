"""
Dallas PawMatch — Streamlit UI
=======================
A coordinator-facing dashboard that wraps the Dallas PawMatch agent with three
tabs: a live agent chat, browseable dog/volunteer directories, and a
record of agent-recommended matches.

Run locally:
    pip install -r requirements.txt
    streamlit run app.py

Deploy:
    See README.md for Streamlit Community Cloud instructions.
"""
from __future__ import annotations

import json
from pathlib import Path

import streamlit as st

from agent import AgentEvent, is_live_mode, run_agent
from tools import (
    load_dogs, load_matches, load_volunteers, get_dog, get_volunteer,
    days_in_care, priority_label, top_candidates, pet_blurbs,
    clarifying_questions,
)

# ---------------- Page config ---------------------------------------------

st.set_page_config(
    page_title="Dallas PawMatch — Agentic Foster Matching",
    page_icon="🐾",
    layout="wide",
)

PRIMARY = "#2C5F2D"
ACCENT = "#F4A261"
INK = "#1F2937"

st.markdown(
    f"""
    <style>
    .pawmatch-hero {{
        background: linear-gradient(135deg, {PRIMARY} 0%, #4A7C59 100%);
        color: white;
        padding: 1.5rem 2rem;
        border-radius: 12px;
        margin-bottom: 1rem;
    }}
    .pawmatch-hero h1 {{ margin: 0; font-size: 2rem; }}
    .pawmatch-hero p {{ margin: 0.25rem 0 0 0; opacity: 0.9; }}
    .urg-critical {{ color: #B91C1C; font-weight: 700; }}
    .urg-high {{ color: #C2410C; font-weight: 600; }}
    .urg-medium {{ color: #B45309; }}
    .urg-low {{ color: #64748B; }}
    .pri-badge {{
        display: inline-block;
        padding: 2px 9px;
        border-radius: 999px;
        font-size: 0.7rem;
        font-weight: 700;
        letter-spacing: 0.04em;
        margin-left: 6px;
        vertical-align: middle;
    }}
    .pri-TOP {{ background:#7F1D1D; color:#FFF; }}
    .pri-HIGH {{ background:#C2410C; color:#FFF; }}
    .pri-ELEVATED {{ background:#F4A261; color:#1F2937; }}
    .pri-STANDARD {{ background:#E5E7EB; color:#374151; }}
    .longest-flag {{
        background: #ECFCCB;
        color: #3F6212;
        border: 1px solid #BEF264;
        padding: 2px 8px;
        border-radius: 6px;
        font-size: 0.78rem;
        font-weight: 600;
    }}
    .status-badge {{
        display: inline-block;
        padding: 1px 8px;
        border-radius: 4px;
        font-size: 0.7rem;
        font-weight: 700;
        letter-spacing: 0.04em;
        margin-left: 6px;
    }}
    .status-available {{ background:#DCFCE7; color:#166534; }}
    .status-on-hold {{ background:#FEF3C7; color:#92400E; }}
    .status-in-foster-trial {{ background:#DBEAFE; color:#1E40AF; }}
    .status-adopted {{ background:#E5E7EB; color:#374151; }}
    .tool-call-card {{
        background: #F8FAFC;
        border-left: 4px solid {ACCENT};
        padding: 0.6rem 0.9rem;
        margin: 0.3rem 0;
        border-radius: 6px;
        font-family: ui-monospace, SFMono-Regular, monospace;
        font-size: 0.85rem;
    }}
    .tool-result-card {{
        background: #F0FDF4;
        border-left: 4px solid {PRIMARY};
        padding: 0.6rem 0.9rem;
        margin: 0.3rem 0;
        border-radius: 6px;
        font-family: ui-monospace, SFMono-Regular, monospace;
        font-size: 0.8rem;
        max-height: 240px;
        overflow-y: auto;
    }}
    </style>
    """,
    unsafe_allow_html=True,
)

st.markdown(
    f"""
    <div class="pawmatch-hero">
      <h1>🐾 Dallas PawMatch</h1>
      <p>Agentic AI that matches stray dogs with the right volunteers and foster families.</p>
    </div>
    """,
    unsafe_allow_html=True,
)

# ---------------- Sidebar -------------------------------------------------

with st.sidebar:
    st.subheader("Agent status")
    if is_live_mode():
        st.success("✅ Live mode — Claude API connected")
    else:
        st.warning("🟡 Demo mode\n\nSet `ANTHROPIC_API_KEY` to enable the live agent.")
    st.divider()
    st.subheader("Try asking")
    st.markdown(
        "- *Find top 3 matches for Sarah.*\n"
        "- *Find a hospice foster for Mochi.*\n"
        "- *Match Tank with a behavioral foster.*\n"
        "- *Match Rosa with the longest-stay dog she could take.*\n"
        "- *Who could foster Atlas the husky?*\n"
        "- *Draft an outreach email to Linda about Mochi.*"
    )
    st.divider()
    st.caption("Matchmaking protocol based on **HASS Competitive Pet Placement** guidance.")
    st.caption("Built with Claude (Anthropic) · Streamlit · Python")

tab_agent, tab_dogs, tab_vols, tab_matches = st.tabs(
    ["🤖 Match Agent", "🐶 Dogs", "👤 Volunteers", "📋 Recorded matches"]
)


# ---------------- Tab 1: Agent --------------------------------------------

def _urgency_badge(u: str) -> str:
    return f"<span class='urg-{u}'>{u.upper()}</span>"


def _priority_badge(label: str) -> str:
    """Pill-shaped badge for the priority bucket."""
    short = label.replace(" PRIORITY", "")  # "TOP PRIORITY" -> "TOP"
    return f"<span class='pri-badge pri-{short}'>{short}</span>"


def _status_badge(status: str) -> str:
    """Status pill (available / on-hold / in-foster-trial / adopted)."""
    pretty = status.replace("-", " ").title()
    return f"<span class='status-badge status-{status}'>{pretty}</span>"


with tab_agent:
    st.subheader("Ask the matchmaker")
    st.caption(
        "The agent will plan, call tools (search dogs, score matches, draft outreach), "
        "and recommend pairings with reasoning."
    )

    if "history" not in st.session_state:
        st.session_state.history = []
    if "trace" not in st.session_state:
        st.session_state.trace = []

    user_input = st.chat_input("e.g. 'Find a hospice foster for Mochi.'")

    # Render prior history
    for turn in st.session_state.history:
        with st.chat_message(turn["role"]):
            st.markdown(turn["text"])

    if user_input:
        st.session_state.history.append({"role": "user", "text": user_input})
        with st.chat_message("user"):
            st.markdown(user_input)

        # Live agent
        with st.chat_message("assistant"):
            trace_box = st.expander("🔎 Agent trace (click to expand)", expanded=True)
            final_box = st.empty()

            full_text = []
            with trace_box:
                for ev in run_agent(user_input):
                    if ev.kind == "thought":
                        st.markdown(f"**🧠 Thinking:** {ev.content}")
                    elif ev.kind == "tool_call":
                        st.markdown(
                            f"<div class='tool-call-card'>🔧 <b>tool_call</b> "
                            f"<code>{ev.content['name']}</code> "
                            f"args={json.dumps(ev.content['input'])}</div>",
                            unsafe_allow_html=True,
                        )
                    elif ev.kind == "tool_result":
                        preview = json.dumps(ev.content["result"], indent=2)[:1200]
                        st.markdown(
                            f"<div class='tool-result-card'>✅ <b>tool_result</b> "
                            f"<code>{ev.content['name']}</code><br/>"
                            f"<pre>{preview}</pre></div>",
                            unsafe_allow_html=True,
                        )
                    elif ev.kind == "final":
                        full_text.append(ev.content)
                    elif ev.kind == "error":
                        st.error(ev.content)

            final = "\n\n".join(full_text) if full_text else "_(no final answer)_"
            final_box.markdown(final)
            st.session_state.history.append({"role": "assistant", "text": final})


# ---------------- Tab 2: Dogs ---------------------------------------------

with tab_dogs:
    dogs = load_dogs()
    st.subheader(f"🐶 Dogs in care · {len(dogs)} total")

    sort_choice = st.radio(
        "Sort by",
        ["Priority (urgency + days)", "Days in care (longest first)", "Urgency only"],
        horizontal=True,
        label_visibility="collapsed",
    )

    if sort_choice.startswith("Priority"):
        ordered = sorted(dogs, key=lambda d: (
            {"critical": 0, "high": 1, "medium": 2, "low": 3}[d["urgency"]] != 0,  # critical first
            -days_in_care(d) - {"critical": 1000, "high": 30, "medium": 20, "low": 10}[d["urgency"]],
        ))
    elif sort_choice.startswith("Days"):
        ordered = sorted(dogs, key=days_in_care, reverse=True)
    else:
        ordered = sorted(dogs, key=lambda x: {"critical": 0, "high": 1, "medium": 2, "low": 3}[x["urgency"]])

    cols = st.columns(2)
    for i, d in enumerate(ordered):
        with cols[i % 2]:
            with st.container(border=True):
                st.markdown(
                    f"### {d['name']}  ·  {_urgency_badge(d['urgency'])}  "
                    f"{_priority_badge(priority_label(d))}  "
                    f"{_status_badge(d.get('status','available'))}",
                    unsafe_allow_html=True,
                )
                st.caption(
                    f"`{d['id']}` · {d['breed']} · {d['age_years']}yr · {d['size']} · "
                    f"{d['energy_level']} energy · **{days_in_care(d)} days in care** · "
                    f"{d['shelter_location']}"
                )
                st.write(d["behavioral_notes"])
                meta = []
                meta.append("👶 kids " + ("✅" if d["good_with_kids"] else "❌"))
                meta.append("🐕 dogs " + ("✅" if d["good_with_dogs"] else "❌"))
                meta.append("🐈 cats " + ("✅" if d["good_with_cats"] else "❌"))
                meta.append("🏠 housetrained " + ("✅" if d["house_trained"] else "❌"))
                if d["medical_needs"] != "none":
                    meta.append(f"💊 {d['medical_needs']}")
                st.markdown(" · ".join(meta))
                st.caption(f"**Ideal home:** {d['ideal_home']}")


# ---------------- Tab 3: Volunteers ---------------------------------------

with tab_vols:
    vols = load_volunteers()
    st.subheader(f"👤 Active volunteers & fosters · {len(vols)} total")
    st.caption(
        "🌱 The badge below indicates a volunteer who has answered "
        "*\"Yes, I'm open to taking the dog who's been waiting longest.\"*"
    )
    cols = st.columns(2)
    for i, v in enumerate(vols):
        with cols[i % 2]:
            with st.container(border=True):
                title = f"### {v['name']}"
                if v.get("open_to_longest_stay"):
                    title += "  <span class='longest-flag'>🌱 open to longest-stay</span>"
                st.markdown(title, unsafe_allow_html=True)
                st.caption(f"`{v['id']}` · {v['city']} · {v['housing']} · "
                           f"{v['experience_level']} · {v['hours_home_per_day']}h/day at home")
                st.markdown("**Roles:** " + ", ".join(v["role_interest"]))
                household = []
                if v["household_children_ages"]:
                    household.append(f"kids ({', '.join(str(a) for a in v['household_children_ages'])})")
                if v["other_pets"]:
                    household.append(f"pets ({', '.join(v['other_pets'])})")
                if v["yard_fenced"]:
                    household.append(f"{v['fence_height_ft']}ft fenced yard")
                if v["allergies"]:
                    household.append("allergies")
                if v["willing_medical_foster"]:
                    household.append("medical-foster ✓")
                if v["willing_behavioral_foster"]:
                    household.append("behavioral-foster ✓")
                if household:
                    st.markdown("**Household:** " + " · ".join(household))
                st.caption(v["schedule_notes"])

                # HASS Top-3 expander
                with st.expander("🎯 Top 3 dogs for this volunteer (HASS protocol)"):
                    tc = top_candidates(v["id"], n=3)
                    if not tc["top_candidates"]:
                        st.warning("No compatible dogs found — every candidate has a hard blocker for this household.")
                    else:
                        for i, c in enumerate(tc["top_candidates"], 1):
                            ls_flag = " 🌱" if c["is_long_stay"] else ""
                            st.markdown(
                                f"**#{i}. {c['dog_name']}** ({c['dog_id']}) · "
                                f"{c['breed']} · {c['days_in_care']}d in care{ls_flag} · "
                                f"score {c['score']:.0f}"
                            )
                            st.caption(c["lead_with_positive"])
                            for r in c["positive_reasons"][:2]:
                                st.caption(f"• {r}")
                            if c["watch_outs"]:
                                st.caption(f"⚠ {c['watch_outs'][0].lstrip('⚠️ ')}")
                        if tc["backups"]:
                            backup_names = ", ".join(
                                f"{b['dog_name']} ({b['dog_id']})" for b in tc["backups"]
                            )
                            st.markdown(f"**Backups:** {backup_names}")
                    cq = clarifying_questions(v["id"])
                    if cq["count"]:
                        st.markdown("**Verify these gray areas first:**")
                        for q in cq["questions"][:2]:
                            st.caption(f"• *{q['topic']}* — {q['question']}")


# ---------------- Tab 4: Recorded matches ---------------------------------

with tab_matches:
    matches = load_matches()
    st.subheader(f"📋 Recorded matches · {len(matches)} total")
    if not matches:
        st.info("No matches recorded yet. Ask the agent to recommend one in the Match Agent tab.")
    else:
        for m in reversed(matches):
            d = get_dog(m["dog_id"])
            v = get_volunteer(m["volunteer_id"])
            with st.container(border=True):
                st.markdown(
                    f"**{m['match_id']}** · {d.get('name','?')} `({m['dog_id']})` "
                    f"→ {v.get('name','?')} `({m['volunteer_id']})`"
                )
                st.caption(f"Status: {m['status']} · Recorded {m['created_at']}")
                if m.get("notes"):
                    st.write(m["notes"])
