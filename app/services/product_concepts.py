"""Parse reference notes into atomic concepts and match them with evidence."""
from __future__ import annotations

import re

from app.services.text_normalization import normalize_match_text, normalized_phrase_present


def build_product_concepts(product: str, description: str, explicit_terms: str = "") -> list[dict]:
    concepts: list[dict] = []
    if product.strip():
        concepts.append({"text": product.strip(), "category": "product", "required": True})

    structured_description = re.sub(r"\s+(?=\d+[.)]\s+[A-Z])", "\n", description)
    for raw_line in re.split(r"[\r\n]+", structured_description):
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", raw_line).strip()
        if not line:
            continue
        category = "product detail"
        body = line
        if ":" in line:
            label, body = line.split(":", 1)
            if len(label.split()) <= 4:
                category = label.strip().casefold()
        # A comma/semicolon/dash in structured notes normally separates facts.
        # Parenthetical camera components joined by '+' stay together.
        parts = [part.strip(" .") for part in re.split(r"\s*[;,—]\s*|\s+-\s+|\s+with\s+(?=\d)", body, flags=re.IGNORECASE) if part.strip(" .")]
        for part in parts:
            concepts.append({"text": part, "category": category, "required": False})

    for term in re.split(r"[,;\r\n]+", explicit_terms):
        if term.strip():
            concepts.append({"text": term.strip(), "category": "key term", "required": True})

    unique: list[dict] = []
    seen: set[str] = set()
    for concept in concepts:
        key = normalize_match_text(concept["text"])
        if len(key) < 2 or key in seen:
            continue
        seen.add(key)
        unique.append({**concept, "id": key.replace(" ", "-")[:80]})
    return unique[:40]


def match_product_concepts(transcript: str, concepts: list[dict]) -> list[dict]:
    normalized_transcript = normalize_match_text(transcript)
    transcript_tokens = set(normalized_transcript.split())
    evidence_units = [unit.strip() for unit in re.split(r"(?<=[.!?])\s+", transcript) if unit.strip()]
    matches = []

    for concept in concepts:
        phrase = concept["text"]
        raw_exact = bool(re.search(rf"\b{re.escape(phrase)}\b", transcript, re.IGNORECASE))
        equivalent = not raw_exact and normalized_phrase_present(transcript, phrase)
        concept_tokens = set(normalize_match_text(phrase).split())
        overlap = len(concept_tokens & transcript_tokens) / max(len(concept_tokens), 1)
        state = "exact" if raw_exact else "equivalent" if equivalent else "probable" if overlap >= 0.67 else "missing"
        evidence = None
        best_overlap = 0.0
        for unit in evidence_units:
            unit_tokens = set(normalize_match_text(unit).split())
            unit_overlap = len(concept_tokens & unit_tokens) / max(len(concept_tokens), 1)
            if unit_overlap > best_overlap:
                best_overlap = unit_overlap
                evidence = unit
        if state == "missing":
            evidence = None
        matches.append(
            {
                **concept,
                "state": state,
                "match_percent": round(overlap * 100, 1),
                "evidence": evidence,
            }
        )
    return matches
