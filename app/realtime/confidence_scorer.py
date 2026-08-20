"""
Rule-based, real-time confidence scoring.

This stays deterministic so the demo can be tested without an LLM. The score
is split into pace and clarity sub-scores so the result is explainable.
"""
import re

FILLER_WORDS = {"um", "uh", "uhh", "like", "you know", "sort of", "kind of", "actually", "basically"}

# A handful of opening words can produce an unrealistically perfect score.
# Live confidence remains hidden until all three evidence thresholds are met.
MIN_LIVE_WORDS = 40
MIN_LIVE_UTTERANCES = 3
MIN_LIVE_DURATION_MS = 20_000


class ConfidenceScorer:
    def __init__(self):
        self._word_count = 0
        self._filler_count = 0
        self._utterance_count = 0
        self._session_start_ms: int | None = None

    def score_chunk(self, text: str, ts_offset_ms: int) -> dict:
        if self._session_start_ms is None:
            self._session_start_ms = ts_offset_ms

        words = re.findall(r"[a-zA-Z']+", text.lower())
        self._word_count += len(words)
        self._filler_count += sum(1 for w in words if w in FILLER_WORDS)
        self._utterance_count += 1

        elapsed_min = max((ts_offset_ms - self._session_start_ms) / 60000, 0.01)
        wpm = self._word_count / elapsed_min
        filler_rate = self._filler_count / max(self._word_count, 1)

        pace_score = self._pace_score(wpm)
        clarity_score = self._clarity_score(filler_rate)
        confidence_score = round((pace_score * 0.45) + (clarity_score * 0.55), 1)
        elapsed_ms = max(ts_offset_ms - self._session_start_ms, 0)
        sample_progress = min(
            self._word_count / MIN_LIVE_WORDS,
            self._utterance_count / MIN_LIVE_UTTERANCES,
            elapsed_ms / MIN_LIVE_DURATION_MS,
        )
        sample_ready = sample_progress >= 1.0

        return {
            "confidence_score": confidence_score,
            "pace_score": round(pace_score, 1),
            "clarity_score": round(clarity_score, 1),
            "words_per_minute": round(wpm, 1),
            "filler_rate": round(filler_rate, 3),
            "utterance_count": self._utterance_count,
            "word_count": self._word_count,
            "sample_ready": sample_ready,
            "sample_progress": round(max(0.0, min(1.0, sample_progress)) * 100, 1),
            "minimum_live_words": MIN_LIVE_WORDS,
            "minimum_live_utterances": MIN_LIVE_UTTERANCES,
            "minimum_live_duration_seconds": MIN_LIVE_DURATION_MS // 1000,
            "score_status": "live_estimate" if sample_ready else "calibrating",
        }

    @staticmethod
    def _pace_score(wpm: float) -> float:
        if wpm < 80:
            return max(0.0, 100 - (80 - wpm) * 1.5)
        if wpm <= 170:
            return 100.0
        return max(0.0, 100 - (wpm - 170) * 1.25)

    @staticmethod
    def _clarity_score(filler_rate: float) -> float:
        if filler_rate <= 0.02:
            return 100.0
        if filler_rate <= 0.08:
            return 95.0 - ((filler_rate - 0.02) / 0.06) * 15
        if filler_rate <= 0.15:
            return 80.0 - ((filler_rate - 0.08) / 0.07) * 25
        return max(0.0, 55.0 - (filler_rate - 0.15) * 250)
