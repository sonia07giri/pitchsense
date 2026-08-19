"""
Rule-based, real-time confidence scoring. Deliberately NOT an LLM call — needs to run
on every transcript chunk with no added latency. Weights are placeholders; tune against
real sessions before trusting the output.
"""
import re

FILLER_WORDS = {"um", "uh", "uhh", "like", "you know", "sort of", "kind of", "actually", "basically"}


class ConfidenceScorer:
    def __init__(self):
        self._word_count = 0
        self._filler_count = 0
        self._session_start_ms: int | None = None

    def score_chunk(self, text: str, ts_offset_ms: int) -> dict:
        if self._session_start_ms is None:
            self._session_start_ms = ts_offset_ms

        words = re.findall(r"[a-zA-Z']+", text.lower())
        self._word_count += len(words)
        self._filler_count += sum(1 for w in words if w in FILLER_WORDS)

        elapsed_min = max((ts_offset_ms - self._session_start_ms) / 60000, 0.01)
        wpm = self._word_count / elapsed_min
        filler_rate = self._filler_count / max(self._word_count, 1)

        # placeholder heuristic — penalize filler rate and pace far outside a 110-160 wpm band
        pace_penalty = max(0, abs(wpm - 135) - 25) * 0.5
        confidence_score = max(0, 100 - filler_rate * 300 - pace_penalty)

        return {
            "confidence_score": round(confidence_score, 1),
            "words_per_minute": round(wpm, 1),
            "filler_rate": round(filler_rate, 3),
        }
