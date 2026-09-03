"""Deterministic concept and token-overlap matching for talking points."""
import re
from typing import Iterable


def _tokenize(text: str) -> set[str]:
    return {token for token in re.findall(r"[a-zA-Z0-9']+", text.lower()) if len(token) > 1}


def _score_local_coverage(transcript: str, points: Iterable[str]) -> dict:
    transcript_tokens = _tokenize(transcript)
    concept_patterns = {
        "customer problem": r"\b(problem|challenge|pain point|need|struggle|difficulty|frustrat\w*)\b",
        "value and benefits": r"\b(benefit|advantage|value|improv\w*|save\w*|help\w*|enable\w*|performance|powerful|durab\w*|rugged|efficient|fast|advanced)\b",
        "pricing and value": r"\b(price|pricing|cost|affordab\w*|competitive price|budget|return on investment|roi)\b",
        "next step / call to action": r"\b(next step|call to action|contact|book|schedule|demo|trial|try|buy|purchase|get started|sign up)\b",
    }
    matches = []

    for point in points:
        point_tokens = _tokenize(point)
        if not point_tokens:
            continue
        concept_match = bool(
            point in concept_patterns
            and re.search(concept_patterns[point], transcript, re.IGNORECASE)
        )
        overlap = 1.0 if concept_match else len(transcript_tokens & point_tokens) / len(point_tokens)
        matches.append(
            {
                "point": point,
                "score": round(overlap * 100, 1),
                "matched": overlap >= 0.5,
                "method": "concept_rules" if concept_match else "token_overlap",
            }
        )

    matched_count = sum(1 for item in matches if item["matched"])
    total = max(len(matches), 1)
    return {
        "coverage_score": round((matched_count / total) * 100, 1),
        "matches": matches,
        "source": "local_rules",
    }


def score_semantic_coverage(transcript: str, required_points: list[str]) -> dict:
    if not transcript.strip() or not required_points:
        return {"coverage_score": 0.0, "matches": [], "source": "empty"}
    return _score_local_coverage(transcript, required_points)
