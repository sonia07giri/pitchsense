"""
LLM calls: periodic pitch-quality checks (rolling transcript window) and the
end-of-session summary report. Deliberately NOT called per-utterance — see
accuracy_scorer.py for why.
"""
import json
import re

from openai import OpenAI

from app.config import settings


def _fallback_accuracy(transcript_window: str, pitch_topic: str) -> dict:
    """Cheap local scorer so the POC remains testable without an OpenAI key."""
    text = transcript_window.lower()
    topic_tokens = [token for token in re.findall(r"[a-zA-Z0-9']+", pitch_topic.lower()) if len(token) > 2]
    topic_mentioned = bool(topic_tokens) and any(token in text for token in topic_tokens)

    filler_hits = sum(1 for word in re.findall(r"[a-zA-Z']+", text) if word in {"um", "uh", "like", "actually", "basically"})
    hedging_hits = sum(
        1
        for phrase in ["maybe", "sort of", "kind of", "i think", "i guess", "probably", "approximately"]
        if phrase in text
    )
    repeated_words = len(re.findall(r"\b(\w+)\s+\1\b", text))

    score = 100
    if topic_tokens and not topic_mentioned:
        score -= 25
    score -= min(30, filler_hits * 5)
    score -= min(20, hedging_hits * 4)
    score -= min(20, repeated_words * 5)
    score = max(0, score)

    notes_parts = []
    if topic_tokens and not topic_mentioned:
        notes_parts.append(f"Pitch did not clearly mention the stated topic: {pitch_topic}.")
    if filler_hits:
        notes_parts.append(f"Detected filler/disfluency markers: {filler_hits}.")
    if hedging_hits:
        notes_parts.append(f"Detected hedging language: {hedging_hits}.")
    if repeated_words:
        notes_parts.append(f"Detected repeated-word stammer proxies: {repeated_words}.")
    if not notes_parts:
        notes_parts.append("Pitch stayed on topic and had few obvious disfluency markers.")

    return {
        "accuracy_score": score,
        "notes": " ".join(notes_parts),
        "supported_claims": [pitch_topic] if topic_mentioned and pitch_topic else [],
        "flagged_claims": [],
        "source": "local_rule_based",
    }


def check_accuracy(transcript_window: str, pitch_topic: str) -> dict:
    """Grades how well the speaker stayed on the stated pitch topic."""
    if not settings.openai_api_key:
        return _fallback_accuracy(transcript_window, pitch_topic)

    prompt = f"""You are grading a sales pitch window.

Stated pitch topic:
"{pitch_topic}"

What the speaker said in this window:
"{transcript_window}"

Return a JSON object:
{{"accuracy_score": <0-100>, "notes": "<briefly explain topic relevance, clarity, filler words, and any unsupported-looking claims>"}}"""

    try:
        client = OpenAI(api_key=settings.openai_api_key)
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
        )
    except Exception as exc:
        fallback = _fallback_accuracy(transcript_window, pitch_topic)
        fallback["source"] = "local_fallback_after_openai_error"
        fallback["notes"] = f'{fallback["notes"]} External evaluator unavailable.'
        fallback["error"] = str(exc)
        return fallback
    raw_content = response.choices[0].message.content or "{}"
    try:
        parsed = json.loads(raw_content)
    except json.JSONDecodeError:
        fallback = _fallback_accuracy(transcript_window, pitch_topic)
        fallback["source"] = "local_fallback_after_unparsed_openai"
        fallback["notes"] = f'{fallback["notes"]} External evaluator returned an unreadable response.'
        return fallback

    score = parsed.get("accuracy_score")
    try:
        score = max(0.0, min(100.0, float(score)))
    except (TypeError, ValueError):
        score = _fallback_accuracy(transcript_window, pitch_topic)["accuracy_score"]

    return {
        "accuracy_score": score,
        "notes": parsed.get("notes", ""),
        "supported_claims": parsed.get("supported_claims", []),
        "flagged_claims": parsed.get("flagged_claims", []),
        "source": "openai",
    }


def generate_report(session_data: dict) -> dict:
    """End-of-session summary — not time-pressured, can use a stronger model + longer prompt."""
    # TODO: build a prompt from session_data (full transcript, facial metrics, keyword hits,
    # accuracy checks) and request a structured coaching summary.
    raise NotImplementedError
