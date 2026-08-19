"""
LLM calls: periodic accuracy checks (rolling transcript window) and the
end-of-session summary report. Deliberately NOT called per-utterance — see
accuracy_scorer.py for why.
"""
import json
import re

from openai import OpenAI

from app.config import settings


def _fallback_accuracy(transcript_window: str, product_facts: list[str]) -> dict:
    """Cheap local scorer so the POC remains testable without an OpenAI key."""
    text = transcript_window.lower()
    unsupported = []

    if re.search(r"\b(24|twenty four)\s*hours?\b", text):
        unsupported.append("Claimed 24 hour battery life, but the fact sheet says up to 18 hours.")
    if "fully submersible" in text or "completely submersible" in text:
        unsupported.append("Claimed full submersion, but the fact sheet only says IP67 waterproof.")
    if "lifetime warranty" in text:
        unsupported.append("Claimed lifetime warranty, but the fact sheet says 12 months, extendable to 24 months.")
    if "same day" in text or "overnight shipping" in text:
        unsupported.append("Claimed faster shipping than the 3-5 business day fact.")

    score = 100 if not unsupported else max(40, 100 - 20 * len(unsupported))
    return {
        "accuracy_score": score,
        "notes": "None found." if not unsupported else " ".join(unsupported),
        "source": "local_fallback",
    }


def check_accuracy(transcript_window: str, product_facts: list[str]) -> dict:
    """Judges claims made in the window against the product's fact sheet."""
    if not settings.openai_api_key:
        return _fallback_accuracy(transcript_window, product_facts)

    facts_block = "\n".join(f"- {f}" for f in product_facts)
    prompt = f"""You are grading a sales pitch for factual accuracy against known product facts.

Product facts:
{facts_block}

What the salesperson said in this window:
"{transcript_window}"

Return a JSON object: {{"accuracy_score": <0-100>, "notes": "<flag any incorrect or unsupported claims, or say none found>"}}"""

    client = OpenAI(api_key=settings.openai_api_key)
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}],
        response_format={"type": "json_object"},
    )
    raw_content = response.choices[0].message.content or "{}"
    try:
        parsed = json.loads(raw_content)
    except json.JSONDecodeError:
        return {"accuracy_score": None, "notes": raw_content, "source": "openai_unparsed"}

    return {
        "accuracy_score": parsed.get("accuracy_score"),
        "notes": parsed.get("notes", ""),
        "source": "openai",
    }


def generate_report(session_data: dict) -> dict:
    """End-of-session summary — not time-pressured, can use a stronger model + longer prompt."""
    # TODO: build a prompt from session_data (full transcript, facial metrics, keyword hits,
    # accuracy checks) and request a structured coaching summary.
    raise NotImplementedError
