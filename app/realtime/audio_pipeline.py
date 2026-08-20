"""
Wires Deepgram streaming transcripts into keyword spotting + confidence scoring.
The pipeline is topic-based now: it uses the spoken pitch topic and generic
sales keywords instead of a hardcoded product catalog.
"""
import re

from app.realtime.keyword_spotter import KeywordSpotter
from app.realtime.confidence_scorer import ConfidenceScorer
from app.realtime.accuracy_scorer import AccuracyScorer


def _topic_keywords(pitch_topic: str) -> list[str]:
    tokens = [token for token in re.findall(r"[a-zA-Z0-9']+", pitch_topic.lower()) if len(token) > 2]
    generic_keywords = [
        "benefit",
        "pricing",
        "price",
        "demo",
        "problem",
        "solution",
        "next step",
        "call to action",
    ]
    topic_phrase = pitch_topic.strip().lower()
    return sorted(set(([topic_phrase] if topic_phrase else []) + tokens + generic_keywords), key=len, reverse=True)


class AudioPipeline:
    def __init__(self, pitch_topic: str):
        self.pitch_topic = pitch_topic
        self.keyword_spotter = KeywordSpotter(_topic_keywords(pitch_topic))
        self.confidence_scorer = ConfidenceScorer()
        self.accuracy_scorer = AccuracyScorer(pitch_topic)

    def on_transcript(self, text: str, is_final: bool, ts_offset_ms: int) -> dict:
        """Call this from the Deepgram callback for every interim/final result."""
        events = {"text": text, "is_final": is_final, "ts_offset_ms": ts_offset_ms}
        if is_final:
            events["keyword_hits"] = self.keyword_spotter.find_hits(text)
            events["confidence"] = self.confidence_scorer.score_chunk(text, ts_offset_ms)
            self.accuracy_scorer.add_transcript(text)
        return events
