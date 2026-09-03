"""Deterministic pitch-quality checks for live windows and final reports."""
import re


def check_accuracy(
    transcript_window: str,
    pitch_topic: str,
    product_description: str = "",
    explicit_key_terms: str = "",
) -> dict:
    """Score topic alignment and delivery language without an external API."""
    text = transcript_window.lower()
    topic_tokens = [token for token in re.findall(r"[a-zA-Z0-9']+", pitch_topic.lower()) if len(token) > 2]
    reference_tokens = {
        token
        for token in re.findall(r"[a-zA-Z0-9']+", f"{pitch_topic} {explicit_key_terms}".lower())
        if len(token) > 2
    }
    transcript_tokens = set(re.findall(r"[a-zA-Z0-9']+", text))
    matched_reference = reference_tokens & transcript_tokens
    topic_mentioned = bool(topic_tokens) and any(token in transcript_tokens for token in topic_tokens)

    filler_hits = sum(
        1 for word in re.findall(r"[a-zA-Z']+", text)
        if word in {"um", "uh", "like", "actually", "basically"}
    )
    hedging_hits = sum(
        1
        for phrase in ["maybe", "sort of", "kind of", "i think", "i guess", "probably", "approximately"]
        if phrase in text
    )
    repeated_words = len(re.findall(r"\b(\w+)\s+\1\b", text))
    detail_markers = len(re.findall(
        r"\b(feature|benefit|performance|battery|display|camera|price|cost|customer|problem|save|improve|faster|durable|warranty|processor|memory|charging)\b|\b\d+(?:\.\d+)?\b",
        text,
    ))
    off_pitch_phrases = sum(
        1
        for phrase in ["can you hear me", "i don't know", "that is what i think", "blah blah", "testing testing"]
        if phrase in text
    )

    score = (62 + min(15, detail_markers * 3)) if topic_mentioned else 15
    score -= min(30, filler_hits * 5)
    score -= min(20, hedging_hits * 4)
    score -= min(20, repeated_words * 5)
    score -= min(25, off_pitch_phrases * 7)
    score = max(0, score)

    notes = []
    if topic_tokens and not topic_mentioned:
        notes.append(f"Pitch did not clearly mention the stated topic: {pitch_topic}.")
    if filler_hits:
        notes.append(f"Detected filler/disfluency markers: {filler_hits}.")
    if hedging_hits:
        notes.append(f"Detected hedging language: {hedging_hits}.")
    if repeated_words:
        notes.append(f"Detected repeated-word stammer proxies: {repeated_words}.")
    if off_pitch_phrases:
        notes.append(f"Detected off-pitch or uncertain speech: {off_pitch_phrases} marker(s).")
    if not notes:
        notes.append("Pitch stayed on topic and had few obvious disfluency markers.")

    return {
        "accuracy_score": score,
        "notes": " ".join(notes),
        "supported_claims": sorted(matched_reference),
        "flagged_claims": [],
        "source": "local_rule_based",
    }
