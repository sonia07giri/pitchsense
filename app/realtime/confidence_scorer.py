"""Deterministic, evidence-aware delivery confidence scoring."""
import re
from collections import Counter

FILLER_WORDS = {"um", "uh", "uhh", "like", "actually", "basically"}
FILLER_PHRASES = {"you know", "sort of", "kind of", "i mean", "i guess"}
NON_LEXICAL_SOUNDS = {"ah", "aah", "eh", "er", "erm", "hm", "hmm", "mm", "mmm", "oh", "uhm"}
MIN_LIVE_WORDS = 40
MIN_LIVE_UTTERANCES = 3
MIN_LIVE_DURATION_MS = 20_000


def count_evidence_words(words: list[str]) -> tuple[int, int]:
    """Return eligible evidence words and discarded hesitation/repetition tokens."""
    filler_sequences = [tuple(phrase.split()) for phrase in FILLER_PHRASES]
    eligible: list[str] = []
    discarded = 0
    previous = None
    index = 0
    while index < len(words):
        matched_phrase = next(
            (phrase for phrase in filler_sequences if tuple(words[index:index + len(phrase)]) == phrase),
            None,
        )
        if matched_phrase:
            discarded += len(matched_phrase)
            index += len(matched_phrase)
            continue
        word = words[index]
        index += 1
        if word in FILLER_WORDS or word in NON_LEXICAL_SOUNDS:
            discarded += 1
            continue
        if word == previous:
            discarded += 1
            continue
        eligible.append(word)
        previous = word

    # Repeating a phrase or the same safe word cannot manufacture evidence.
    # Four occurrences still allow normal function words in a natural pitch.
    counts = Counter(eligible)
    capped_count = sum(min(count, 4) for count in counts.values())
    discarded += len(eligible) - capped_count
    return capped_count, discarded


class ConfidenceScorer:
    def __init__(self):
        self._chunks: list[str] = []
        self._utterance_count = 0
        self._session_start_ms: int | None = None

    def score_chunk(self, text: str, ts_offset_ms: int) -> dict:
        if self._session_start_ms is None:
            self._session_start_ms = ts_offset_ms
        self._chunks.append(text)
        self._utterance_count += 1
        return self.score_text(
            " ".join(self._chunks),
            max(ts_offset_ms - self._session_start_ms, 0),
            self._utterance_count,
            live=True,
        )

    @classmethod
    def score_text(cls, text: str, duration_ms: int, utterance_count: int, live: bool = False) -> dict:
        words = re.findall(r"[a-zA-Z']+", text.lower())
        word_count = len(words)
        evidence_word_count, excluded_evidence_word_count = count_evidence_words(words)
        duration_ms = max(duration_ms, 0)
        duration_min = duration_ms / 60_000
        wpm = word_count / duration_min if duration_min > 0 else 0.0
        normalized_text = " ".join(words)

        filler_count = sum(1 for word in words if word in FILLER_WORDS)
        filler_count += sum(
            len(re.findall(rf"\b{re.escape(phrase)}\b", normalized_text))
            for phrase in FILLER_PHRASES
        )
        filler_rate = filler_count / max(word_count, 1)
        repetition_count = len(re.findall(r"\b([a-zA-Z']+)\s+\1\b", normalized_text))

        pace_score = cls._pace_score(wpm) if word_count else 0.0
        clarity_score = cls._clarity_score(filler_rate) if word_count else 0.0
        clarity_score = max(0.0, clarity_score - min(35.0, repetition_count * 10.0))
        raw_score = (pace_score * 0.45) + (clarity_score * 0.55)

        word_evidence = min(1.0, evidence_word_count / MIN_LIVE_WORDS)
        duration_evidence = min(1.0, duration_ms / MIN_LIVE_DURATION_MS)
        utterance_evidence = min(1.0, utterance_count / MIN_LIVE_UTTERANCES)
        evidence_factor = (word_evidence * 0.70) + (duration_evidence * 0.20) + (utterance_evidence * 0.10)
        if evidence_word_count == 0:
            evidence_factor = 0.0
        confidence_score = round(raw_score * evidence_factor, 1)

        sample_ready = evidence_word_count >= MIN_LIVE_WORDS and utterance_count >= MIN_LIVE_UTTERANCES and duration_ms >= MIN_LIVE_DURATION_MS
        if evidence_word_count == 0:
            status = "no_speech"
        elif live and not sample_ready:
            status = "calibrating"
        elif not sample_ready:
            status = "limited_evidence"
        else:
            status = "live_estimate" if live else "final"

        return {
            "confidence_score": confidence_score,
            "raw_delivery_score": round(raw_score, 1),
            "pace_score": round(pace_score, 1),
            "clarity_score": round(clarity_score, 1),
            "words_per_minute": round(wpm, 1),
            "filler_rate": round(filler_rate, 3),
            "filler_count": filler_count,
            "repetition_count": repetition_count,
            "utterance_count": utterance_count,
            "word_count": word_count,
            "evidence_word_count": evidence_word_count,
            "excluded_evidence_word_count": excluded_evidence_word_count,
            "observed_duration_seconds": round(duration_ms / 1000, 1),
            "evidence_factor": round(evidence_factor, 3),
            "evidence_percent": round(evidence_factor * 100, 1),
            "sample_ready": sample_ready,
            "sample_progress": round(evidence_factor * 100, 1),
            "minimum_live_words": MIN_LIVE_WORDS,
            "minimum_live_utterances": MIN_LIVE_UTTERANCES,
            "minimum_live_duration_seconds": MIN_LIVE_DURATION_MS // 1000,
            "score_status": status,
        }

    @staticmethod
    def _pace_score(wpm: float) -> float:
        if wpm <= 0:
            return 0.0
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
