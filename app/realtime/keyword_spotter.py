"""Cheap, real-time keyword matching against the live transcript. No ML — just regex."""
import re


class KeywordSpotter:
    def __init__(self, keywords: list[str]):
        # word-boundary, case-insensitive; sorted longest-first so multi-word phrases match before substrings
        self.keywords = sorted(keywords, key=len, reverse=True)
        self._patterns = [
            (kw, re.compile(rf"\b{re.escape(kw)}\b", re.IGNORECASE)) for kw in self.keywords
        ]

    def find_hits(self, text: str) -> list[dict]:
        hits = []
        for keyword, pattern in self._patterns:
            for match in pattern.finditer(text):
                start = max(0, match.start() - 20)
                end = min(len(text), match.end() + 20)
                hits.append({"keyword": keyword, "context": text[start:end].strip()})
        return hits
