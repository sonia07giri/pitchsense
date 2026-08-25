"""Fast hybrid keyword extraction for final transcript chunks.

Configured terms provide deterministic product/talking-point coverage. A
conservative keyphrase extractor also surfaces meaningful product qualities
that cannot be known from the product name alone.
"""
import re

from app.services.text_normalization import normalized_phrase_present


STOP_WORDS = {
    "about", "after", "also", "and", "are", "being", "combine", "combines", "consists", "could", "designed",
    "does", "from", "have", "help", "into", "just", "like", "more",
    "most", "much", "purpose", "really", "series", "shall", "some",
    "than", "that", "the", "their", "them", "then", "these", "they", "thing",
    "things", "this", "those", "very", "what", "when", "where", "which",
    "while", "with", "would", "your", "you're", "will", "talking",
}

SIGNAL_TERMS = {
    "advanced", "affordable", "analytics", "automated", "battery", "benefit",
    "competitive", "cooling", "core", "cost", "customer", "display", "displays",
    "durability", "durable", "efficient", "fast", "feature", "gaming", "grade",
    "high-performance", "innovation", "laptop", "laptops", "lightweight",
    "multitasking", "performance", "powerful", "price", "pricing", "processor",
    "processors", "refresh", "reliable", "rugged", "secure", "solution", "speed",
    "standard", "warranty", "wireless",
}


class KeywordSpotter:
    @staticmethod
    def stop_words() -> set[str]:
        return STOP_WORDS

    def __init__(self, keywords: list[str]):
        self.keywords = sorted(keywords, key=len, reverse=True)
        self._patterns = [
            (keyword, re.compile(rf"\b{re.escape(keyword)}\b", re.IGNORECASE))
            for keyword in self.keywords
        ]

    def find_hits(self, text: str) -> list[dict]:
        hits = []
        for keyword, pattern in self._patterns:
            for match in pattern.finditer(text):
                start = max(0, match.start() - 20)
                end = min(len(text), match.end() + 20)
                hits.append(
                    {
                        "keyword": keyword,
                        "context": text[start:end].strip(),
                        "source": "configured",
                    }
                )

        exact_keywords = {item["keyword"].casefold() for item in hits}
        for keyword in self.keywords:
            if keyword.casefold() not in exact_keywords and normalized_phrase_present(text, keyword):
                hits.append(
                    {
                        "keyword": keyword,
                        "context": text.strip(),
                        "source": "normalized_equivalent",
                    }
                )

        configured = {item["keyword"].casefold() for item in hits}
        for phrase in self._extract_keyphrases(text):
            if phrase.casefold() not in configured:
                hits.append({"keyword": phrase, "context": text.strip(), "source": "extracted"})
        return hits

    @staticmethod
    def _extract_keyphrases(text: str) -> list[str]:
        raw_tokens = re.findall(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*", text)
        tokens = [token.lower() for token in raw_tokens]
        candidates: list[str] = []

        for index, token in enumerate(tokens):
            if len(token) < 3 or token in STOP_WORDS:
                continue
            is_signal = (
                token in SIGNAL_TERMS
                or "-" in token
                or any(char.isdigit() for char in token)
                or (raw_tokens[index].isupper() and len(token) >= 3)
            )
            if not is_signal:
                continue

            start = index
            if index > 0 and tokens[index - 1] not in STOP_WORDS and len(tokens[index - 1]) >= 3:
                start = index - 1
            end = index + 1
            if end < len(tokens) and tokens[end] not in STOP_WORDS and len(tokens[end]) >= 3:
                end += 1
            candidates.append(" ".join(tokens[start:end]))

        selected: list[str] = []
        unique_candidates = list(dict.fromkeys(candidates))
        for candidate in sorted(unique_candidates, key=lambda value: -len(value.split())):
            if any(re.search(rf"\b{re.escape(candidate)}\b", existing) for existing in selected):
                continue
            selected.append(candidate)
        return selected[:16]
