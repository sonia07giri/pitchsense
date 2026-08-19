"""
Wires Deepgram streaming transcripts into keyword spotting + confidence scoring.
TODO: connect to app.services.deepgram_client.make_live_connection and forward
raw audio bytes received over the WebSocket into connection.send(chunk).
"""
from app.realtime.keyword_spotter import KeywordSpotter
from app.realtime.confidence_scorer import ConfidenceScorer
from app.realtime.accuracy_scorer import AccuracyScorer
from app.services.product_kb import get_product


class AudioPipeline:
    def __init__(self, product_id: str):
        product = get_product(product_id)
        self.keyword_spotter = KeywordSpotter(product["keywords"])
        self.confidence_scorer = ConfidenceScorer()
        self.accuracy_scorer = AccuracyScorer(product_id)

    def on_transcript(self, text: str, is_final: bool, ts_offset_ms: int) -> dict:
        """Call this from the Deepgram callback for every interim/final result."""
        events = {"text": text, "is_final": is_final, "ts_offset_ms": ts_offset_ms}
        if is_final:
            events["keyword_hits"] = self.keyword_spotter.find_hits(text)
            events["confidence"] = self.confidence_scorer.score_chunk(text, ts_offset_ms)
            self.accuracy_scorer.add_transcript(text)
        return events
