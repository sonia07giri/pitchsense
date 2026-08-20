"""Semantic matching for required talking points.

Uses OpenAI embeddings when an API key is available. Falls back to a simple
token-overlap heuristic so the POC still works offline.
"""
import math
import re
from typing import Iterable

from openai import OpenAI

from app.config import settings

_client = None


def _tokenize(text: str) -> set[str]:
    return {token for token in re.findall(r"[a-zA-Z0-9']+", text.lower()) if len(token) > 1}


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    numerator = sum(x * y for x, y in zip(a, b))
    denom_a = math.sqrt(sum(x * x for x in a))
    denom_b = math.sqrt(sum(y * y for y in b))
    if denom_a == 0 or denom_b == 0:
        return 0.0
    return numerator / (denom_a * denom_b)


def _embedding_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(api_key=settings.openai_api_key)
    return _client


def _semantic_score_fallback(transcript: str, points: Iterable[str]) -> dict:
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
        if overlap >= 0.5:
            matches.append(
                {
                    "point": point,
                    "score": round(overlap * 100, 1),
                    "matched": True,
                    "method": "concept_rules" if concept_match else "token_overlap",
                }
            )
        else:
            matches.append(
                {
                    "point": point,
                    "score": round(overlap * 100, 1),
                    "matched": False,
                    "method": "token_overlap",
                }
            )

    matched_count = sum(1 for item in matches if item["matched"])
    total = max(len(matches), 1)
    return {
        "coverage_score": round((matched_count / total) * 100, 1),
        "matches": matches,
        "source": "fallback",
    }


def score_semantic_coverage(transcript: str, required_points: list[str]) -> dict:
    if not transcript.strip() or not required_points:
        return {"coverage_score": 0.0, "matches": [], "source": "empty"}

    if not settings.openai_api_key:
        return _semantic_score_fallback(transcript, required_points)

    try:
        client = _embedding_client()
        inputs = [transcript, *required_points]
        response = client.embeddings.create(model="text-embedding-3-small", input=inputs)
        embeddings = [item.embedding for item in response.data]
        transcript_vec = embeddings[0]
        point_vecs = embeddings[1:]

        matches = []
        for point, vec in zip(required_points, point_vecs):
            similarity = _cosine_similarity(transcript_vec, vec)
            matched = similarity >= 0.78
            matches.append(
                {
                    "point": point,
                    "score": round(similarity * 100, 1),
                    "matched": matched,
                    "method": "openai_embeddings",
                }
            )

        matched_count = sum(1 for item in matches if item["matched"])
        total = max(len(matches), 1)
        return {
            "coverage_score": round((matched_count / total) * 100, 1),
            "matches": matches,
            "source": "openai_embeddings",
        }
    except Exception:
        return _semantic_score_fallback(transcript, required_points)
