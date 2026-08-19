"""
Orchestrates the periodic (not per-utterance) accuracy check. ws_session.py calls
maybe_run_check() on a timer (config.accuracy_check_interval_seconds) with the
transcript accumulated since the last check.
"""
from app.services.llm_eval import check_accuracy
from app.services.product_kb import get_product


class AccuracyScorer:
    def __init__(self, product_id: str):
        self.product = get_product(product_id)
        self._buffer: list[str] = []

    def add_transcript(self, text: str):
        self._buffer.append(text)

    def flush_and_check(self) -> dict | None:
        if not self._buffer:
            return None
        window_text = " ".join(self._buffer)
        self._buffer = []
        return check_accuracy(window_text, self.product["facts"])
