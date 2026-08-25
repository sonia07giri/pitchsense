"""
LLM calls: periodic pitch-quality checks (rolling transcript window) and the
end-of-session summary report. Deliberately NOT called per-utterance — see
accuracy_scorer.py for why.
"""
import json
import re

from openai import OpenAI

from app.config import settings


def _fallback_accuracy(
    transcript_window: str,
    pitch_topic: str,
    product_description: str = "",
    explicit_key_terms: str = "",
) -> dict:
    """Cheap local scorer so the POC remains testable without an OpenAI key."""
    text = transcript_window.lower()
    topic_tokens = [token for token in re.findall(r"[a-zA-Z0-9']+", pitch_topic.lower()) if len(token) > 2]
    reference_tokens = {
        token for token in re.findall(r"[a-zA-Z0-9']+", f"{pitch_topic} {explicit_key_terms}".lower())
        if len(token) > 2
    }
    transcript_tokens = set(re.findall(r"[a-zA-Z0-9']+", text))
    matched_reference = reference_tokens & transcript_tokens
    topic_mentioned = bool(topic_tokens) and any(token in transcript_tokens for token in topic_tokens)

    filler_hits = sum(1 for word in re.findall(r"[a-zA-Z']+", text) if word in {"um", "uh", "like", "actually", "basically"})
    hedging_hits = sum(
        1
        for phrase in ["maybe", "sort of", "kind of", "i think", "i guess", "probably", "approximately"]
        if phrase in text
    )
    repeated_words = len(re.findall(r"\b(\w+)\s+\1\b", text))

    # Description completeness and keyword coverage must not masquerade as
    # factual accuracy. The local fallback can judge topic alignment and
    # delivery language only; grounded claim verification requires a KB.
    detail_markers = len(re.findall(
        r"\b(feature|benefit|performance|battery|display|camera|price|cost|customer|problem|save|improve|faster|durable|warranty|processor|memory|charging)\b|\b\d+(?:\.\d+)?\b",
        text,
    ))
    off_pitch_phrases = sum(1 for phrase in ["can you hear me", "i don't know", "that is what i think", "blah blah", "testing testing"] if phrase in text)
    # Naming the product is not enough for a correct pitch. The local scorer
    # cannot award 100 without grounded claim verification.
    score = (62 + min(15, detail_markers * 3)) if topic_mentioned else 15
    score -= min(30, filler_hits * 5)
    score -= min(20, hedging_hits * 4)
    score -= min(20, repeated_words * 5)
    score -= min(25, off_pitch_phrases * 7)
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
    if off_pitch_phrases:
        notes_parts.append(f"Detected off-pitch or uncertain speech: {off_pitch_phrases} marker(s).")
    if not notes_parts:
        notes_parts.append("Pitch stayed on topic and had few obvious disfluency markers.")

    return {
        "accuracy_score": score,
        "notes": " ".join(notes_parts),
        "supported_claims": sorted(matched_reference),
        "flagged_claims": [],
        "source": "local_rule_based",
    }


def check_accuracy(
    transcript_window: str,
    pitch_topic: str,
    product_description: str = "",
    explicit_key_terms: str = "",
) -> dict:
    """Grades how well the speaker stayed on the stated pitch topic."""
    if not settings.openai_api_key:
        return _fallback_accuracy(transcript_window, pitch_topic, product_description, explicit_key_terms)

    prompt = f"""You are grading a sales pitch window.

Stated pitch topic:
"{pitch_topic}"

Approved product description/reference context:
"{product_description}"

Optional key terms the user explicitly wants to practise:
"{explicit_key_terms}"

What the speaker said in this window:
"{transcript_window}"

The description may be incomplete and is reference context, not a script.
Do not penalize the speaker for omitting a description detail or for using a
valid synonym. Judge the COMPLETED PITCH for topic alignment, coherent product
claims, clarity, contradictions, and obvious off-pitch/test chatter. Merely
naming the product is not enough for a high score. Garbled, vague, unsupported,
or mostly unrelated speech must score low even when pace is fluent. Do not claim
factual verification when the reference does not contain the fact.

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
        fallback = _fallback_accuracy(transcript_window, pitch_topic, product_description, explicit_key_terms)
        fallback["source"] = "local_fallback_after_openai_error"
        fallback["notes"] = f'{fallback["notes"]} External evaluator unavailable.'
        fallback["error"] = str(exc)
        return fallback
    raw_content = response.choices[0].message.content or "{}"
    try:
        parsed = json.loads(raw_content)
    except json.JSONDecodeError:
        fallback = _fallback_accuracy(transcript_window, pitch_topic, product_description, explicit_key_terms)
        fallback["source"] = "local_fallback_after_unparsed_openai"
        fallback["notes"] = f'{fallback["notes"]} External evaluator returned an unreadable response.'
        return fallback

    score = parsed.get("accuracy_score")
    try:
        score = max(0.0, min(100.0, float(score)))
    except (TypeError, ValueError):
        score = _fallback_accuracy(transcript_window, pitch_topic, product_description, explicit_key_terms)["accuracy_score"]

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
