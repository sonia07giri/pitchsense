"""
Wires Deepgram streaming transcripts into keyword spotting + confidence scoring.
The pipeline is topic-based now: it uses the spoken pitch topic and generic
sales keywords instead of a hardcoded product catalog.
"""
import re

from app.realtime.keyword_spotter import KeywordSpotter, SIGNAL_TERMS
from app.realtime.confidence_scorer import ConfidenceScorer
from app.realtime.accuracy_scorer import AccuracyScorer


def product_reference_keywords(
    pitch_topic: str,
    product_description: str = "",
    explicit_key_terms: str = "",
) -> list[str]:
    tokens = [token for token in re.findall(r"[a-zA-Z0-9']+", pitch_topic.lower()) if len(token) > 2]
    topic_phrase = pitch_topic.strip().lower()
    explicit_phrases = [
        phrase.strip().lower()
        for phrase in re.split(r"[,;\n]+", explicit_key_terms)
        if len(phrase.strip()) >= 2
    ]
    explicit_tokens = [
        token.lower()
        for phrase in explicit_phrases
        for token in re.findall(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*", phrase)
        if len(token) >= 2
    ]
    description_tokens = [
        token.lower()
        for token in re.findall(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*", product_description)
        if len(token) >= 3
        and token.lower() not in KeywordSpotter.stop_words()
        and (
            token.lower() in SIGNAL_TERMS
            or token.isupper()
            or any(char.isdigit() for char in token)
            or "-" in token
        )
    ]
    return sorted(
        set(([topic_phrase] if topic_phrase else []) + tokens + explicit_phrases + explicit_tokens + description_tokens),
        key=len,
        reverse=True,
    )[:30]


def _topic_keywords(pitch_topic: str, product_description: str = "", explicit_key_terms: str = "") -> list[str]:
    generic_keywords = ["benefit", "pricing", "price", "demo", "problem", "solution", "next step", "call to action"]
    return sorted(set(product_reference_keywords(pitch_topic, product_description, explicit_key_terms) + generic_keywords), key=len, reverse=True)[:50]


class AudioPipeline:
    def __init__(self, pitch_topic: str, product_description: str = "", explicit_key_terms: str = ""):
        self.pitch_topic = pitch_topic
        self.product_description = product_description
        self.explicit_key_terms = explicit_key_terms
        self.reference_keywords = _topic_keywords(pitch_topic, product_description, explicit_key_terms)
        self.keyword_spotter = KeywordSpotter(self.reference_keywords)
        self.confidence_scorer = ConfidenceScorer()
        self.accuracy_scorer = AccuracyScorer(pitch_topic, product_description, explicit_key_terms)

    def on_transcript(self, text: str, is_final: bool, ts_offset_ms: int) -> dict:
        """Call this from the Deepgram callback for every interim/final result."""
        events = {"text": text, "is_final": is_final, "ts_offset_ms": ts_offset_ms}
        if is_final:
            events["keyword_hits"] = self.keyword_spotter.find_hits(text)
            events["confidence"] = self.confidence_scorer.score_chunk(text, ts_offset_ms)
            self.accuracy_scorer.add_transcript(text)
        return events
