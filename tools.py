"""
Dallas PawMatch Tools
==============
Tools that the agentic AI can call to look up dogs/volunteers, score
compatibility, draft outreach, and record matches.

Each tool returns a JSON-serializable dict so the agent can reason over
structured results.
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).parent / "data"
MATCHES_FILE = DATA_DIR / "matches.json"


# ---------- Data loading ----------------------------------------------------

def _load_json(name: str) -> list[dict[str, Any]]:
    path = DATA_DIR / name
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_dogs() -> list[dict[str, Any]]:
    return _load_json("dogs.json")


def load_volunteers() -> list[dict[str, Any]]:
    return _load_json("volunteers.json")


def load_matches() -> list[dict[str, Any]]:
    if not MATCHES_FILE.exists():
        return []
    with open(MATCHES_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_matches(matches: list[dict[str, Any]]) -> None:
    with open(MATCHES_FILE, "w", encoding="utf-8") as f:
        json.dump(matches, f, indent=2)


# ---------- Priority & shelter-stay helpers --------------------------------

URGENCY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1}


def _today() -> date:
    """Today's date. Pulled out so tests / docs can patch it."""
    return date.today()


def days_in_care(dog: dict[str, Any]) -> int:
    """How many days the dog has been at the shelter."""
    intake = date.fromisoformat(dog["intake_date"])
    return max(0, (_today() - intake).days)


def priority_score(dog: dict[str, Any]) -> float:
    """Combined priority. Critical urgency always tops (hospice / medical
    can't wait). Otherwise priority = days_in_care + (urgency_rank * 10),
    so long-stay dogs naturally rise even if they were marked low urgency
    on intake."""
    base = URGENCY_RANK.get(dog["urgency"], 1)
    if base == 4:  # critical
        return 1000.0 + days_in_care(dog)
    return float(days_in_care(dog) + base * 10)


def priority_label(dog: dict[str, Any]) -> str:
    """Human-readable bucket for the UI."""
    s = priority_score(dog)
    if s >= 1000:
        return "TOP PRIORITY"
    if s >= 50:
        return "HIGH PRIORITY"
    if s >= 30:
        return "ELEVATED"
    return "STANDARD"


# ---------- Tool implementations -------------------------------------------

def list_dogs(min_urgency: str = "low",
              size: str | None = None,
              sort: str = "urgency",
              max_results: int = 20) -> dict[str, Any]:
    """Return a slim list of dogs at or above a given urgency.

    sort:
      - 'urgency' (default): static urgency field, critical first
      - 'priority': combined urgency + days_in_care (long-stay dogs rise)
      - 'days': longest-stay first, ignoring urgency
    """
    dogs = load_dogs()
    cutoff = URGENCY_RANK.get(min_urgency, 1)
    filtered = [d for d in dogs if URGENCY_RANK.get(d["urgency"], 1) >= cutoff]
    if size:
        filtered = [d for d in filtered if d["size"] == size]

    if sort == "priority":
        filtered.sort(key=priority_score, reverse=True)
    elif sort == "days":
        filtered.sort(key=days_in_care, reverse=True)
    else:  # 'urgency'
        filtered.sort(key=lambda d: URGENCY_RANK.get(d["urgency"], 1), reverse=True)

    slim = [
        {
            "id": d["id"], "name": d["name"], "breed": d["breed"],
            "size": d["size"], "energy_level": d["energy_level"],
            "urgency": d["urgency"],
            "days_in_care": days_in_care(d),
            "priority": priority_label(d),
            "ideal_home": d["ideal_home"],
        }
        for d in filtered[:max_results]
    ]
    return {"count": len(slim), "dogs": slim}


def list_volunteers(role: str | None = None,
                    housing: str | None = None,
                    willing_medical: bool | None = None,
                    willing_behavioral: bool | None = None,
                    max_results: int = 20) -> dict[str, Any]:
    """Return a slim list of volunteers/fosters, optionally filtered."""
    vols = load_volunteers()
    if role:
        vols = [v for v in vols if role in v["role_interest"]]
    if housing:
        vols = [v for v in vols if v["housing"] == housing]
    if willing_medical is not None:
        vols = [v for v in vols if v["willing_medical_foster"] == willing_medical]
    if willing_behavioral is not None:
        vols = [v for v in vols if v["willing_behavioral_foster"] == willing_behavioral]
    slim = [
        {
            "id": v["id"], "name": v["name"], "city": v["city"],
            "role_interest": v["role_interest"],
            "experience_level": v["experience_level"],
            "housing": v["housing"],
            "preferred_size": v["preferred_size"],
            "preferred_energy": v["preferred_energy"],
        }
        for v in vols[:max_results]
    ]
    return {"count": len(slim), "volunteers": slim}


def get_dog(dog_id: str) -> dict[str, Any]:
    """Return the full dog profile."""
    for d in load_dogs():
        if d["id"] == dog_id:
            return d
    return {"error": f"Dog {dog_id} not found"}


def get_volunteer(volunteer_id: str) -> dict[str, Any]:
    """Return the full volunteer profile."""
    for v in load_volunteers():
        if v["id"] == volunteer_id:
            return v
    return {"error": f"Volunteer {volunteer_id} not found"}


def score_match(dog_id: str, volunteer_id: str) -> dict[str, Any]:
    """Compute a deterministic compatibility score with hard-constraint checks
    and human-readable reasons. The agent will use this as ground truth and
    add narrative reasoning on top."""
    dog = get_dog(dog_id)
    vol = get_volunteer(volunteer_id)
    if "error" in dog or "error" in vol:
        return {"error": "Dog or volunteer not found", "dog": dog, "volunteer": vol}

    score = 50.0  # baseline
    reasons: list[str] = []
    blockers: list[str] = []

    # --- HARD CONSTRAINTS ---
    has_kids = bool(vol["household_children_ages"])
    if has_kids and not dog["good_with_kids"]:
        blockers.append(f"{dog['name']} is not safe with children; volunteer has kids aged "
                        f"{vol['household_children_ages']}.")
    has_cats = "cat" in vol["other_pets"]
    if has_cats and not dog["good_with_cats"]:
        blockers.append(f"{dog['name']} is not cat-safe; volunteer has cats.")
    has_dogs = "dog" in vol["other_pets"]
    if has_dogs and not dog["good_with_dogs"]:
        blockers.append(f"{dog['name']} is not dog-safe; volunteer has another dog.")

    # Hypoallergenic requirement
    if vol.get("allergies"):
        breed = dog["breed"].lower()
        hypo = any(b in breed for b in ["poodle", "bichon", "schnauzer", "shih tzu"])
        if not hypo:
            blockers.append(f"Volunteer has dander allergies; {dog['breed']} is not hypoallergenic.")

    # Escape-artist needs tall fence
    if "escape-artist" in dog["temperament"]:
        if not vol["yard_fenced"] or vol["fence_height_ft"] < 6:
            blockers.append(f"{dog['name']} is an escape artist and needs a 6ft+ fenced yard.")

    # Apartment vs large/very-high-energy dog
    if vol["housing"] == "apartment" and dog["size"] == "large" and dog["energy_level"] in ("high", "very-high"):
        blockers.append(f"{dog['name']} is large and very high-energy; not suitable for an apartment.")

    # Beagle in apartment (vocal)
    if vol["housing"] == "apartment" and "vocal" in dog["temperament"] and dog["energy_level"] == "high":
        blockers.append(f"{dog['name']} is vocal and high-energy; apartment neighbors will struggle.")

    # Medical foster requirement
    if dog["medical_needs"] not in ("none", "needs sweater in cold weather", ""):
        if not vol["willing_medical_foster"] and "medication" in dog["medical_needs"].lower():
            blockers.append(f"{dog['name']} requires daily medication; volunteer hasn't opted into medical foster.")

    # Behavioral foster requirement
    if any(t in dog["temperament"] for t in ["leash-reactive", "fearful-of-men", "anxious-around-strangers"]):
        if not vol["willing_behavioral_foster"]:
            reasons.append(f"⚠️  {dog['name']} has behavioral needs and volunteer hasn't opted into behavioral foster (soft block).")
            score -= 15

    # --- POSITIVE SIGNALS ---
    if dog["size"] in vol["preferred_size"]:
        score += 10
        reasons.append(f"Size match: volunteer prefers {vol['preferred_size']}, dog is {dog['size']}.")
    if dog["energy_level"] in vol["preferred_energy"]:
        score += 10
        reasons.append(f"Energy match: volunteer prefers {vol['preferred_energy']}, dog is {dog['energy_level']}.")

    # Experience for difficult dogs
    difficult = (dog["energy_level"] == "very-high"
                 or "fearful-of-men" in dog["temperament"]
                 or "leash-reactive" in dog["temperament"]
                 or "escape-artist" in dog["temperament"])
    if difficult and vol["experience_level"] in ("experienced", "very-experienced"):
        score += 12
        reasons.append("Experienced handler matches a challenging dog.")
    elif difficult and vol["experience_level"] == "beginner":
        score -= 20
        reasons.append("⚠️  Beginner volunteer + challenging dog is risky.")

    # Hospice match
    if dog["urgency"] == "critical" and "hospice-foster" in vol.get("role_interest", []):
        score += 25
        reasons.append("Hospice-qualified foster + critical-urgency senior — strong match.")

    # House-training in progress + work-from-home volunteer
    if not dog["house_trained"] and vol["hours_home_per_day"] >= 10:
        score += 8
        reasons.append("Volunteer is home enough hours to support house-training.")
    elif not dog["house_trained"] and vol["hours_home_per_day"] < 6:
        score -= 10
        reasons.append("Dog is not house-trained but volunteer is rarely home.")

    # Velcro / separation anxiety
    if "clingy" in dog["temperament"] and vol["hours_home_per_day"] >= 10:
        score += 8
        reasons.append("Clingy dog + work-from-home volunteer.")

    # Ex-racer / couch potato in apartment
    if "couch-potato" in dog["temperament"] and vol["housing"] == "apartment":
        score += 6
        reasons.append("Mellow dog suits apartment life.")

    # City proximity
    if vol["city"].lower() in dog["shelter_location"].lower():
        score += 4
        reasons.append("Same neighborhood — easy logistics.")

    # Clamp
    score = max(0.0, min(100.0, score))

    if blockers:
        verdict = "INCOMPATIBLE"
    elif score >= 80:
        verdict = "EXCELLENT_MATCH"
    elif score >= 65:
        verdict = "GOOD_MATCH"
    elif score >= 50:
        verdict = "POSSIBLE_MATCH"
    else:
        verdict = "WEAK_MATCH"

    return {
        "dog_id": dog_id,
        "dog_name": dog["name"],
        "volunteer_id": volunteer_id,
        "volunteer_name": vol["name"],
        "score": round(score, 1),
        "verdict": verdict,
        "blockers": blockers,
        "reasons": reasons,
    }


def record_match(dog_id: str, volunteer_id: str, notes: str = "") -> dict[str, Any]:
    """Persist a recommended match so coordinators can follow up."""
    matches = load_matches()
    record = {
        "match_id": f"M{len(matches)+1:04d}",
        "dog_id": dog_id,
        "volunteer_id": volunteer_id,
        "notes": notes,
        "created_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "status": "pending-coordinator-review",
    }
    matches.append(record)
    _save_matches(matches)
    return {"recorded": True, "match": record}


def draft_outreach(volunteer_id: str, dog_id: str, tone: str = "warm") -> dict[str, Any]:
    """Build a starter email the coordinator can edit before sending. The
    *agent* is encouraged to rewrite this in a more personalized way; this is
    a fallback template tool."""
    dog = get_dog(dog_id)
    vol = get_volunteer(volunteer_id)
    if "error" in dog or "error" in vol:
        return {"error": "Lookup failed"}
    subject = f"Could you foster {dog['name']}? (rescue match from Dallas PawMatch)"
    body = (
        f"Hi {vol['name'].split()[0]},\n\n"
        f"Thank you so much for signing up to help with our rescue program. "
        f"I think you might be a wonderful match for {dog['name']}, a {dog['age_years']}-year-old "
        f"{dog['breed']} who came into our care on {dog['intake_date']}.\n\n"
        f"Why we thought of you: {dog['ideal_home']}\n\n"
        f"A bit about {dog['name']}: {dog['behavioral_notes']}\n\n"
        f"Would you be open to a meet-and-greet at {dog['shelter_location']} this week? "
        f"No pressure either way — even hearing 'not this one' helps us learn what you're looking for.\n\n"
        f"With gratitude,\nThe Rescue Coordinator Team"
    )
    return {"to": vol["email"], "subject": subject, "body": body, "tone": tone}


def _positive_lead(dog: dict[str, Any]) -> str:
    """One-sentence positive lead for any dog, before any caveats.
    Following HASS guidance: 'Lead with the positive during the matchmaking
    conversation.'"""
    upbeat = {"friendly", "playful", "smart", "loyal", "goofy", "snuggly",
              "sweet", "calm", "couch-potato", "gentle", "mellow",
              "lap-dog", "curious", "affectionate-once-warmed-up"}
    pos = [t for t in dog.get("temperament", []) if t in upbeat]
    if pos:
        return f"{dog['name']} is " + " and ".join(pos[:2]) + "."
    return f"{dog['name']} is a wonderful dog who deserves a loving home."


def top_candidates(volunteer_id: str, n: int = 3,
                   include_backups: bool = True) -> dict[str, Any]:
    """Return the top-N compatible dogs for a volunteer plus 2 backups.

    Implements HASS Competitive Pet Placement guidance: 'Identify 3-5 pets
    that may fit their interests... give a high-level overview of the top
    3 pets that may fit their preferences. If a pet is not selected,
    offer an overview of the 2 remaining backup options.'

    Excludes dogs with hard blockers. Prioritizes long-stay dogs in ties.
    """
    vol = get_volunteer(volunteer_id)
    if "error" in vol:
        return vol

    dogs = load_dogs()
    scored = []
    for d in dogs:
        sm = score_match(d["id"], volunteer_id)
        if sm["blockers"]:
            continue  # exclude incompatible per HASS — only present matches that work
        days = days_in_care(d)
        scored.append({
            "dog_id": d["id"],
            "dog_name": d["name"],
            "breed": d["breed"],
            "age_years": d["age_years"],
            "size": d["size"],
            "energy_level": d["energy_level"],
            "days_in_care": days,
            "is_long_stay": days >= 21,
            "priority": priority_label(d),
            "score": sm["score"],
            "verdict": sm["verdict"],
            "positive_reasons": [r for r in sm["reasons"] if not r.startswith("⚠")],
            "watch_outs": [r for r in sm["reasons"] if r.startswith("⚠")],
            "lead_with_positive": _positive_lead(d),
            "ideal_home": d["ideal_home"],
            "shelter_location": d["shelter_location"],
        })

    # Tiebreak: longer stay first when scores tie (HASS LOS guidance)
    scored.sort(key=lambda x: (x["score"], x["days_in_care"]), reverse=True)

    top = scored[:n]
    backups = scored[n:n + 2] if include_backups else []

    # If no long-stay dog made it into the top-N but the volunteer flagged
    # open_to_longest_stay, surface the longest-stay compatible dog separately.
    long_stay_callout = None
    if vol.get("open_to_longest_stay") and not any(c["is_long_stay"] for c in top):
        ls = sorted(scored, key=lambda c: c["days_in_care"], reverse=True)
        if ls and ls[0]["days_in_care"] >= 21:
            long_stay_callout = ls[0]

    return {
        "volunteer_id": volunteer_id,
        "volunteer_name": vol["name"],
        "open_to_longest_stay": vol.get("open_to_longest_stay", False),
        "top_candidates": top,
        "backups": backups,
        "long_stay_callout": long_stay_callout,
        "total_compatible": len(scored),
        "total_evaluated": len(dogs),
    }


def pet_blurbs(dog_id: str) -> dict[str, Any]:
    """Return HASS-style approved-language blurbs for sensitive topics related
    to a specific dog. Use these to keep coordinator-volunteer conversations
    consistent and to lead with positive framing.

    Topics returned (only those that apply to this dog):
      - lead: one-line positive lead for ANY dog
      - medical: medication / chronic conditions
      - fearful: shy / fear-based / flight-risk behaviors
      - leash: leash reactivity
      - dogs: dog-dog compatibility
      - cats: dog-cat compatibility
      - long_stay: kennel-stay context if applicable
    """
    dog = get_dog(dog_id)
    if "error" in dog:
        return dog

    blurbs: dict[str, str] = {"lead": _positive_lead(dog)}

    # Medical (HASS: 'highlight the basics, monetary considerations, long-term care')
    med = dog.get("medical_needs", "none") or "none"
    if "medication" in med.lower():
        blurbs["medical"] = (
            f"{dog['name']} takes daily medication to manage an ongoing health condition. "
            "Many fosters tell us this becomes routine within the first week. We provide a "
            "starter supply, dosing instructions, and our vet team is on call for questions."
        )
    elif med not in ("none", ""):
        blurbs["medical"] = (
            f"{dog['name']} has {med}. We give you a clear care plan and check in regularly. "
            "Most of these needs are very manageable with a little routine."
        )

    # Fearful / flight risk
    fearful_traits = {"fearful-of-men", "anxious-around-strangers", "shy",
                      "fearful", "scared"}
    if any(t in dog.get("temperament", []) for t in fearful_traits):
        blurbs["fearful"] = (
            f"{dog['name']} has shown nervous or fearful behaviors with us. We recommend "
            "taking introductions slowly and giving them time to adjust to a new environment. "
            "Many dogs like this come out of their shell within a few weeks once they feel "
            "safe. We're happy to provide additional resources to make the transition easy."
        )

    # Leash skills
    if "leash-reactive" in dog.get("temperament", []):
        blurbs["leash"] = (
            f"{dog['name']} can be reactive to other dogs while on leash. With practice this "
            "is one of the most trainable behaviors. Our behavior team can connect you with "
            "foster-friendly group classes and one-on-one coaching to set you both up for success."
        )

    # Dog compatibility
    if dog.get("good_with_dogs"):
        blurbs["dogs"] = (
            f"{dog['name']} has had positive interactions with other dogs in our shelter "
            "playgroups, so we expect them to do well with a dog sibling given a slow intro."
        )
    else:
        blurbs["dogs"] = (
            f"{dog['name']} has done best as the only dog. They'll thrive in a single-pet "
            "household where they can have your full attention."
        )

    # Cat compatibility
    if dog.get("good_with_cats"):
        blurbs["cats"] = (
            f"{dog['name']} has shown calm, respectful interest in cats during evaluations, "
            "so we expect them to do well with cat siblings given a slow introduction."
        )
    else:
        blurbs["cats"] = (
            f"{dog['name']} should go to a cat-free home — they've shown a strong prey drive "
            "during evaluations and a cat-free environment will keep everyone safe."
        )

    # Long-stay context
    days = days_in_care(dog)
    if days >= 21:
        blurbs["long_stay"] = (
            f"{dog['name']} has been with us {days} days. Long shelter stays are hard on "
            "even the most resilient dogs, so seeing them placed soon is a real priority. "
            "Most dogs decompress beautifully once they're out of a kennel environment."
        )

    return {"dog_id": dog_id, "dog_name": dog["name"], "blurbs": blurbs}


def clarifying_questions(volunteer_id: str) -> dict[str, Any]:
    """Generate conversational-interview-style questions to verify gray
    areas in a volunteer's intake form. HASS guidance: 'Verify any gray
    areas on their form or clarify any notes they may have entered.'

    Returns a list of topic + question pairs the coordinator should walk
    through before recommending a specific dog.
    """
    vol = get_volunteer(volunteer_id)
    if "error" in vol:
        return vol

    questions: list[dict[str, str]] = []

    if "dog" in vol.get("other_pets", []):
        questions.append({
            "topic": "dog-dog compatibility",
            "question": ("When you say you want a dog who's good with other dogs, are "
                         "you looking for one who can specifically live with your "
                         "current dog, or one who can also mingle at the dog park or "
                         "with friends' dogs?"),
        })

    if "high" in vol.get("preferred_energy", []) or "very-high" in vol.get("preferred_energy", []):
        questions.append({
            "topic": "energy expectations",
            "question": ("When you say you want a high-energy dog, are you thinking "
                         "daily long hikes/runs, or shorter active sessions with "
                         "puzzle toys and training in between?"),
        })

    if not vol.get("willing_behavioral_foster"):
        questions.append({
            "topic": "training capacity",
            "question": ("Some dogs need extra patience around specific triggers (like "
                         "fear-based reactions to strangers, or leash reactivity). Is "
                         "that something you'd be open to with our support, or would "
                         "you prefer a confident, easygoing dog?"),
        })

    if vol.get("housing") == "apartment" and "large" not in vol.get("preferred_size", []):
        questions.append({
            "topic": "apartment size flexibility",
            "question": ("We have some larger but very low-energy dogs (greyhounds, "
                         "mature labs) who do beautifully in apartments. Are you open "
                         "to those, or strictly looking for small/medium?"),
        })

    if vol.get("hours_home_per_day", 8) < 6:
        questions.append({
            "topic": "alone-time tolerance",
            "question": ("You're out of the house a fair bit. Are you set up for "
                         "midday walks (dog walker, family member, doggy daycare), or "
                         "should we focus on dogs who are confident being alone?"),
        })

    if vol.get("open_to_longest_stay"):
        questions.append({
            "topic": "longest-stay framing",
            "question": ("You said you're open to taking the dog who's been waiting "
                         "longest. Want me to lead with our longest-stay options, or "
                         "balance long-stay with what fits your lifestyle?"),
        })

    return {
        "volunteer_id": volunteer_id,
        "volunteer_name": vol["name"],
        "count": len(questions),
        "questions": questions,
    }


def match_longest_stay(volunteer_id: str, max_attempts: int = 12) -> dict[str, Any]:
    """Iterate dogs strictly from longest-stay to shortest (with critical
    urgency dogs always considered first), scoring each against the
    volunteer. Return the first dog with no hard blockers, plus the full
    ranked attempt log so the coordinator can see why earlier candidates
    were skipped.

    Use this tool when a volunteer's `open_to_longest_stay` flag is true,
    or when the coordinator explicitly asks to place the longest-stay dog
    first. Critical-urgency dogs (hospice/medical) take precedence even
    over long-stay dogs because their need is time-sensitive in a
    different way.
    """
    vol = get_volunteer(volunteer_id)
    if "error" in vol:
        return vol

    dogs = load_dogs()
    # Critical first (hospice/medical can't wait), then strictly by
    # days_in_care descending — i.e., longest stay to shortest.
    dogs.sort(key=lambda d: (
        URGENCY_RANK.get(d["urgency"], 1) == 4,  # critical first
        days_in_care(d),                          # then longest-stay
    ), reverse=True)

    attempts: list[dict[str, Any]] = []
    chosen: dict[str, Any] | None = None
    for d in dogs[:max_attempts]:
        sm = score_match(d["id"], volunteer_id)
        record = {
            "dog_id": d["id"],
            "dog_name": d["name"],
            "days_in_care": days_in_care(d),
            "urgency": d["urgency"],
            "priority": priority_label(d),
            "score": sm["score"],
            "verdict": sm["verdict"],
            "blockers": sm["blockers"],
        }
        attempts.append(record)
        if not sm["blockers"] and chosen is None:
            chosen = {
                **sm,
                "days_in_care": days_in_care(d),
                "priority": priority_label(d),
            }

    return {
        "volunteer_id": volunteer_id,
        "volunteer_name": vol["name"],
        "open_to_longest_stay": vol.get("open_to_longest_stay", False),
        "chosen": chosen,
        "attempts_considered": len(attempts),
        "attempts": attempts,
    }


# ---------- Tool registry --------------------------------------------------

TOOL_SCHEMAS = [
    {
        "name": "list_dogs",
        "description": "List dogs available for foster/volunteering, optionally filtered by minimum urgency or size. Returns slim profiles including days_in_care and priority label. Sort by 'urgency' (default), 'priority' (combined urgency + days), or 'days' (longest-stay first).",
        "input_schema": {
            "type": "object",
            "properties": {
                "min_urgency": {"type": "string", "enum": ["low", "medium", "high", "critical"], "description": "Only return dogs at or above this urgency."},
                "size": {"type": "string", "enum": ["small", "medium", "large"], "description": "Optional size filter."},
                "sort": {"type": "string", "enum": ["urgency", "priority", "days"], "description": "Sort order. Use 'priority' or 'days' when long-stay dogs need to be placed.", "default": "urgency"},
                "max_results": {"type": "integer", "description": "Cap on results.", "default": 20},
            },
            "required": [],
        },
    },
    {
        "name": "list_volunteers",
        "description": "List volunteers and foster applicants, optionally filtered. Returns slim profiles.",
        "input_schema": {
            "type": "object",
            "properties": {
                "role": {"type": "string", "description": "e.g. 'foster', 'hospice-foster', 'volunteer-walker', 'transport', 'behavioral-foster'."},
                "housing": {"type": "string", "enum": ["apartment", "house"]},
                "willing_medical": {"type": "boolean"},
                "willing_behavioral": {"type": "boolean"},
                "max_results": {"type": "integer", "default": 20},
            },
            "required": [],
        },
    },
    {
        "name": "get_dog",
        "description": "Get a dog's full profile by id (e.g. 'D003').",
        "input_schema": {
            "type": "object",
            "properties": {"dog_id": {"type": "string"}},
            "required": ["dog_id"],
        },
    },
    {
        "name": "get_volunteer",
        "description": "Get a volunteer's full profile by id (e.g. 'V004').",
        "input_schema": {
            "type": "object",
            "properties": {"volunteer_id": {"type": "string"}},
            "required": ["volunteer_id"],
        },
    },
    {
        "name": "score_match",
        "description": "Compute a deterministic compatibility score (0-100) between a dog and a volunteer, with hard-constraint blockers and reasons. ALWAYS call this before recommending a match.",
        "input_schema": {
            "type": "object",
            "properties": {
                "dog_id": {"type": "string"},
                "volunteer_id": {"type": "string"},
            },
            "required": ["dog_id", "volunteer_id"],
        },
    },
    {
        "name": "record_match",
        "description": "Persist a recommended dog-volunteer pairing for coordinator review. Use only after score_match returns a good or excellent verdict and the user has not asked you to hold off.",
        "input_schema": {
            "type": "object",
            "properties": {
                "dog_id": {"type": "string"},
                "volunteer_id": {"type": "string"},
                "notes": {"type": "string", "description": "Reasoning summary for the coordinator."},
            },
            "required": ["dog_id", "volunteer_id"],
        },
    },
    {
        "name": "draft_outreach",
        "description": "Generate a starter outreach email to send to a volunteer about a specific dog. The coordinator will edit before sending.",
        "input_schema": {
            "type": "object",
            "properties": {
                "volunteer_id": {"type": "string"},
                "dog_id": {"type": "string"},
                "tone": {"type": "string", "enum": ["warm", "professional", "urgent"], "default": "warm"},
            },
            "required": ["volunteer_id", "dog_id"],
        },
    },
    {
        "name": "match_longest_stay",
        "description": "Find the highest-priority dog (longest-stay or critical) that is compatible with a volunteer. Iterates from longest-stay to shortest, scoring each, and returns the first dog with no hard blockers along with the full ranked attempt log. Use this tool whenever a volunteer's `open_to_longest_stay` flag is true, or when the coordinator explicitly asks to place a long-stay dog. Always call get_volunteer first to confirm the open_to_longest_stay flag.",
        "input_schema": {
            "type": "object",
            "properties": {
                "volunteer_id": {"type": "string"},
                "max_attempts": {"type": "integer", "description": "Max number of dogs to consider before giving up.", "default": 12},
            },
            "required": ["volunteer_id"],
        },
    },
    {
        "name": "top_candidates",
        "description": "Return the top N (default 3) compatible dogs for a volunteer, plus 2 backups. Implements HASS Competitive Pet Placement matchmaking guidance: 'Identify 3-5 pets that may fit their interests... If a pet is not selected, offer an overview of the 2 remaining backup options.' Use this as the default recommendation tool when a coordinator asks to match a volunteer with a dog. Excludes dogs with hard blockers.",
        "input_schema": {
            "type": "object",
            "properties": {
                "volunteer_id": {"type": "string"},
                "n": {"type": "integer", "description": "Number of top candidates to return.", "default": 3},
                "include_backups": {"type": "boolean", "default": True},
            },
            "required": ["volunteer_id"],
        },
    },
    {
        "name": "pet_blurbs",
        "description": "Return HASS-approved-language talking points (blurbs) for sensitive topics about a specific dog: medical needs, fearful behaviors, leash skills, dog/cat compatibility, long-stay context. Use these in volunteer-facing communications and outreach drafts to keep messaging consistent and to lead with positive framing.",
        "input_schema": {
            "type": "object",
            "properties": {"dog_id": {"type": "string"}},
            "required": ["dog_id"],
        },
    },
    {
        "name": "clarifying_questions",
        "description": "Generate conversational-interview-style questions to verify gray areas in a volunteer's intake form (e.g., 'good with dogs' could mean live-with vs. mingle-in-public). Per HASS guidance: 'Verify any gray areas on their form before recommending pets.' Call this BEFORE top_candidates when a volunteer's preferences are ambiguous.",
        "input_schema": {
            "type": "object",
            "properties": {"volunteer_id": {"type": "string"}},
            "required": ["volunteer_id"],
        },
    },
]


TOOL_HANDLERS = {
    "list_dogs": list_dogs,
    "list_volunteers": list_volunteers,
    "get_dog": get_dog,
    "get_volunteer": get_volunteer,
    "score_match": score_match,
    "record_match": record_match,
    "draft_outreach": draft_outreach,
    "match_longest_stay": match_longest_stay,
    "top_candidates": top_candidates,
    "pet_blurbs": pet_blurbs,
    "clarifying_questions": clarifying_questions,
}


def run_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name not in TOOL_HANDLERS:
        return {"error": f"Unknown tool {name}"}
    try:
        return TOOL_HANDLERS[name](**args)
    except TypeError as e:
        return {"error": f"Bad arguments for {name}: {e}"}
