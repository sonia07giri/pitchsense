import asyncio
import uuid
from datetime import datetime
import re
from pathlib import Path
from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app.models.db import (
    AccuracyCheck,
    FacialMetric,
    KeywordHit,
    Session as SessionModel,
    SessionContext,
    TranscriptEvent,
    TranscriptWord,
    async_session_maker,
)
from app.realtime.confidence_scorer import ConfidenceScorer, FILLER_WORDS, count_evidence_words
from app.realtime.audio_pipeline import product_reference_keywords
from app.services.llm_eval import check_accuracy
from app.services.semantic_matcher import score_semantic_coverage
from app.services.text_normalization import normalize_match_text, normalized_phrase_present
from app.services.product_concepts import build_product_concepts, match_product_concepts

router = APIRouter(prefix="/sessions", tags=["sessions"])
health_router = APIRouter(tags=["debug"])


@health_router.get("/health")
async def health():
    return {"status": "ok"}


@health_router.get("/runtime")
async def runtime_status():
    from app.config import settings

    model_path = Path(settings.facial_model_path)
    return {
        "deepgram_configured": bool(settings.deepgram_api_key),
        "openai_configured": bool(settings.openai_api_key),
        "facial_enabled": bool(settings.enable_facial_analysis),
        "facial_model_path": settings.facial_model_path,
        "facial_model_exists": model_path.exists(),
        "facial_ready": bool(settings.enable_facial_analysis and model_path.exists()),
    }


@router.post("/")
async def create_session(
    pitch_topic: str,
    salesperson_name: str,
    product_description: str,
    key_terms: str = "",
):
    if not pitch_topic.strip() or not salesperson_name.strip() or len(product_description.strip()) < 20:
        raise HTTPException(status_code=400, detail="name, product, and a meaningful product description are required")

    async with async_session_maker() as db:
        session = SessionModel(product_id=pitch_topic.strip(), salesperson_name=salesperson_name.strip())
        db.add(session)
        await db.flush()
        db.add(
            SessionContext(
                session_id=session.id,
                pitch_goal=product_description.strip(),
                salesperson_role=key_terms.strip() or None,
            )
        )
        await db.commit()
        await db.refresh(session)
        return {"session_id": str(session.id)}


@router.post("/{session_id}/end")
async def end_session(session_id: uuid.UUID):
    async with async_session_maker() as db:
        session = await db.get(SessionModel, session_id)
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")
        session.ended_at = datetime.utcnow()
        await db.commit()
        # TODO: enqueue arq job here to generate the end-of-session report
        return {"status": "ended"}


@router.get("/{session_id}/report")
async def get_report(session_id: uuid.UUID):
    async with async_session_maker() as db:
        session = await db.get(SessionModel, session_id)
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")

        transcript_events = (
            await db.scalars(
                select(TranscriptEvent)
                .where(TranscriptEvent.session_id == session_id)
                .order_by(TranscriptEvent.ts_offset_ms)
            )
        ).all()
        keyword_hits = (
            await db.scalars(
                select(KeywordHit)
                .where(KeywordHit.session_id == session_id)
                .order_by(KeywordHit.ts_offset_ms)
            )
        ).all()
        facial_metrics = (
            await db.scalars(
                select(FacialMetric)
                .where(FacialMetric.session_id == session_id)
                .order_by(FacialMetric.ts_offset_ms)
            )
        ).all()
        accuracy_checks = (
            await db.scalars(
                select(AccuracyCheck)
                .where(AccuracyCheck.session_id == session_id)
                .order_by(AccuracyCheck.window_end_ms)
            )
        ).all()
        transcript_words = (
            await db.scalars(
                select(TranscriptWord)
                .where(TranscriptWord.session_id == session_id)
                .order_by(TranscriptWord.start_ms)
            )
        ).all()
        context = await db.get(SessionContext, session_id)

    final_transcript = " ".join(event.text for event in transcript_events if event.is_final)
    pitch_topic = session.product_id
    product_description = context.pitch_goal if context and context.pitch_goal else ""
    explicit_key_terms = context.salesperson_role if context and context.salesperson_role else ""
    expected_product_keywords = product_reference_keywords(pitch_topic, product_description, explicit_key_terms)
    matched_product_keywords = [
        keyword for keyword in expected_product_keywords if _phrase_present(final_transcript, keyword)
    ]
    missing_product_keywords = [
        keyword for keyword in expected_product_keywords if keyword not in matched_product_keywords
    ]
    product_concepts = build_product_concepts(pitch_topic, product_description, explicit_key_terms)
    concept_matches = match_product_concepts(final_transcript, product_concepts)
    mentioned_keywords = sorted({hit.keyword for hit in keyword_hits})
    required_talking_points = _build_talking_points(pitch_topic)
    mentioned_talking_points = [
        point for point in required_talking_points if _phrase_present(final_transcript, point)
    ]
    missing_talking_points = [
        point for point in required_talking_points if point not in mentioned_talking_points
    ]

    transcript_analysis = _analyze_transcript(transcript_events)
    try:
        semantic_coverage = score_semantic_coverage(final_transcript, required_talking_points)
    except Exception as exc:
        semantic_coverage = {
            "coverage_score": 0.0,
            "matches": [],
            "source": "fallback_error",
            "error": str(exc),
        }

    accuracy_notes = [check.notes for check in accuracy_checks if check.notes]
    raw_accuracy_score = None
    accuracy_source = "unavailable"
    if final_transcript.strip():
        # Rolling checks are live coaching signals. Grade the final pitch once
        # so inconsistent partial windows cannot inflate the report.
        final_accuracy_result = await asyncio.to_thread(
            check_accuracy,
            final_transcript,
            pitch_topic,
            product_description,
            explicit_key_terms,
        )
        raw_accuracy_score = final_accuracy_result.get("accuracy_score")
        if final_accuracy_result.get("notes"):
            accuracy_notes.append(f"Final-pitch evaluation: {final_accuracy_result['notes']}")
        accuracy_source = f"final_full_transcript:{final_accuracy_result.get('source', 'unknown')}"

    session_duration_ms = _session_duration_ms(session, transcript_events)
    timing_analysis = _timing_analysis(transcript_words, transcript_events, transcript_analysis["word_count"])
    pitch_order = _pitch_order_analysis(final_transcript)
    vocal_analysis = _confidence_from_events(
        transcript_events,
        final_transcript,
        session_duration_ms,
    )
    facial_analysis = _facial_delivery_analysis(facial_metrics)
    blink_analysis = _blink_analysis(facial_metrics, session_duration_ms)
    confidence_analysis = _combined_confidence(vocal_analysis, facial_analysis)
    accuracy_analysis = _evidence_adjusted_accuracy(
        raw_accuracy_score,
        transcript_analysis["evidence_word_count"],
        transcript_analysis["word_count"],
    )
    accuracy_score = accuracy_analysis["accuracy_score"]
    transcription_confidence = _average(
        [event.confidence * 100 for event in transcript_events if event.is_final and event.confidence is not None]
    )
    facial_score = facial_analysis["facial_delivery_score"]
    keyword_coverage_score = _score_from_items(len(mentioned_talking_points), len(required_talking_points))
    semantic_coverage_score = semantic_coverage["coverage_score"]
    concept_credit = sum(1.0 if item["state"] in {"exact", "equivalent"} else 0.5 if item["state"] == "probable" else 0.0 for item in concept_matches)
    product_keyword_score = round((concept_credit / max(len(concept_matches), 1)) * 100, 1)
    correct_pitch_coverage_score = round((product_keyword_score * 0.60) + (semantic_coverage_score * 0.40), 1)
    delivery_confidence_score = confidence_analysis["confidence_score"]
    confidence_analysis = _relevance_adjusted_confidence(
        confidence_analysis, accuracy_score, correct_pitch_coverage_score
    )
    confidence_score = confidence_analysis["confidence_score"]
    overall_score = _weighted_overall(
        {
            "accuracy_score": accuracy_score,
            "keyword_coverage_score": correct_pitch_coverage_score,
            "delivery_score": confidence_score,
            "facial_score": facial_score,
        }
    )
    readiness_status, readiness_label = _readiness_result(
        overall_score, accuracy_score, correct_pitch_coverage_score, accuracy_analysis["score_status"]
    )
    coaching = _friendly_coaching(timing_analysis, concept_matches, pitch_order, blink_analysis, facial_analysis)

    return {
        "session": {
            "session_id": str(session.id),
            "pitch_topic": pitch_topic,
            "product_description": product_description,
            "key_terms": explicit_key_terms,
            "salesperson_name": session.salesperson_name,
            "started_at": session.started_at,
            "ended_at": session.ended_at,
        },
        "summary": {
            "final_transcript": final_transcript,
            "overall_score": overall_score,
            "readiness_status": readiness_status,
            "readiness_label": readiness_label,
            "accuracy_score": accuracy_score,
            "accuracy_source": accuracy_source,
            "accuracy_status": accuracy_analysis["score_status"],
            "accuracy_breakdown": accuracy_analysis,
            "confidence_score": confidence_score,
            "delivery_confidence_score": delivery_confidence_score,
            "confidence_status": confidence_analysis["score_status"],
            "confidence_breakdown": confidence_analysis,
            "delivery_score": confidence_score,
            "transcription_confidence": transcription_confidence,
            "facial_score": facial_score,
            "keyword_coverage": {
                "mentioned": mentioned_keywords,
                "required": required_talking_points,
                "mentioned_talking_points": mentioned_talking_points,
                "missing_talking_points": missing_talking_points,
                "score": keyword_coverage_score,
                "semantic_score": semantic_coverage_score,
                "correct_pitch_score": correct_pitch_coverage_score,
                "product_keyword_score": product_keyword_score,
                "expected_product_keywords": expected_product_keywords,
                "matched_product_keywords": matched_product_keywords,
                "missing_product_keywords": missing_product_keywords,
                "concept_matches": concept_matches,
                "semantic_matches": semantic_coverage["matches"],
            },
            "accuracy_notes": accuracy_notes,
            "word_count": transcript_analysis["word_count"],
            "evidence_word_count": transcript_analysis["evidence_word_count"],
            "filler_word_count": transcript_analysis["filler_word_count"],
            "pause_count": transcript_analysis["pause_count"],
            "repeat_phrase_count": transcript_analysis["repeat_phrase_count"],
            "stammer_proxy_count": transcript_analysis["stammer_proxy_count"],
            "speech_rate_wpm": transcript_analysis["speech_rate_wpm"],
            "timing_analysis": timing_analysis,
            "pitch_order": pitch_order,
            "blink_analysis": blink_analysis,
            "coaching": coaching,
            "final_utterance_count": len([event for event in transcript_events if event.is_final]),
        },
        "events": {
            "transcript": [
                {
                    "text": event.text,
                    "is_final": event.is_final,
                    "confidence": event.confidence,
                    "ts_offset_ms": event.ts_offset_ms,
                }
                for event in transcript_events
            ],
            "keyword_hits": [
                {
                    "keyword": hit.keyword,
                    "context": hit.context,
                    "ts_offset_ms": hit.ts_offset_ms,
                }
                for hit in keyword_hits
            ],
            "facial_metrics": [
                {
                    "ts_offset_ms": metric.ts_offset_ms,
                    "engagement_score": metric.engagement_score,
                    "expressiveness_score": metric.expressiveness_score,
                    "gaze_proxy_score": metric.gaze_proxy_score,
                    "raw": _safe_json(metric.raw),
                }
                for metric in facial_metrics
            ],
            "accuracy_checks": [
                {
                    "window_start_ms": check.window_start_ms,
                    "window_end_ms": check.window_end_ms,
                    "accuracy_score": check.accuracy_score,
                    "notes": check.notes,
                }
                for check in accuracy_checks
            ],
            "transcript_words": [
                {"word": word.word, "start_ms": word.start_ms, "end_ms": word.end_ms, "confidence": word.confidence}
                for word in transcript_words
            ],
        },
    }


def _build_talking_points(pitch_topic: str) -> list[str]:
    topic = pitch_topic.strip()
    points = [topic] if topic else []
    points.extend(
        [
            "customer problem",
            "value and benefits",
            "pricing and value",
            "next step / call to action",
        ]
    )
    return points


def _average(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 1)


def _confidence_from_events(
    events: list[TranscriptEvent],
    final_transcript: str,
    duration_ms: int,
) -> dict:
    """Score the completed Deepgram transcript against the actual session length."""
    final_events = sorted(
        (event for event in events if event.is_final and event.text.strip()),
        key=lambda event: event.ts_offset_ms,
    )
    return ConfidenceScorer.score_text(
        final_transcript,
        duration_ms,
        len(final_events),
        live=False,
    )


def _session_duration_ms(session: SessionModel, events: list[TranscriptEvent]) -> int:
    if session.ended_at and session.started_at:
        return max(0, int((session.ended_at - session.started_at).total_seconds() * 1000))
    return max((event.ts_offset_ms for event in events), default=0)


def _evidence_adjusted_accuracy(
    raw_score: float | None,
    evidence_word_count: int,
    total_word_count: int,
) -> dict:
    minimum_words = 40
    evidence_factor = min(1.0, evidence_word_count / minimum_words)
    score = round(raw_score * evidence_factor, 1) if raw_score is not None else None
    if raw_score is None:
        status = "unavailable"
    elif evidence_word_count == 0:
        status = "no_speech"
    elif evidence_word_count < minimum_words:
        status = "limited_evidence"
    else:
        status = "final"
    return {
        "accuracy_score": score,
        "raw_accuracy_score": raw_score,
        "evidence_factor": round(evidence_factor, 3),
        "evidence_percent": round(evidence_factor * 100, 1),
        "word_count": total_word_count,
        "evidence_word_count": evidence_word_count,
        "minimum_words": minimum_words,
        "score_status": status,
    }


def _facial_delivery_analysis(metrics: list[FacialMetric]) -> dict:
    engagement = _average([m.engagement_score for m in metrics if m.engagement_score is not None])
    expressiveness = _average([m.expressiveness_score for m in metrics if m.expressiveness_score is not None])
    gaze = _average([m.gaze_proxy_score for m in metrics if m.gaze_proxy_score is not None])
    available = [value for value in (engagement, expressiveness, gaze) if value is not None]
    if not available:
        score = None
    else:
        weighted = []
        if gaze is not None:
            weighted.append((gaze, 0.50))
        if engagement is not None:
            weighted.append((engagement, 0.20))
        if expressiveness is not None:
            weighted.append((expressiveness, 0.30))
        total_weight = sum(weight for _, weight in weighted)
        score = round(sum(value * weight for value, weight in weighted) / total_weight, 1)
    return {
        "facial_delivery_score": score,
        "gaze_score": gaze,
        "engagement_score": engagement,
        "expressiveness_score": expressiveness,
        "frame_count": len(metrics),
    }


def _combined_confidence(vocal: dict, facial: dict) -> dict:
    facial_score = facial["facial_delivery_score"]
    raw_vocal_score = vocal["raw_delivery_score"]
    if vocal["evidence_word_count"] == 0:
        combined_raw = 0.0
    elif facial_score is None:
        combined_raw = raw_vocal_score
    else:
        combined_raw = (raw_vocal_score * 0.60) + (facial_score * 0.40)
    score = round(combined_raw * vocal["evidence_factor"], 1)
    return {
        **vocal,
        "confidence_score": score,
        "combined_raw_score": round(combined_raw, 1),
        "vocal_weight": 60.0 if facial_score is not None else 100.0,
        "facial_weight": 40.0 if facial_score is not None else 0.0,
        "facial": facial,
    }


def _score_from_items(value: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round(min(100.0, (value / total) * 100), 1)


def _weighted_overall(summary: dict) -> float | None:
    components: list[tuple[float, float]] = []

    if summary.get("accuracy_score") is not None:
        components.append((summary["accuracy_score"], 0.40))
    if summary.get("keyword_coverage_score") is not None:
        components.append((summary["keyword_coverage_score"], 0.35))
    if summary.get("delivery_score") is not None:
        components.append((summary["delivery_score"], 0.25))
    # Facial delivery is already included in confidence; do not count it twice.

    if not components:
        return None

    total_weight = sum(weight for _, weight in components)
    return round(sum(score * weight for score, weight in components) / total_weight, 1)


def _relevance_adjusted_confidence(confidence: dict, accuracy_score: float | None, coverage_score: float) -> dict:
    """Turn delivery confidence into sales confidence using pitch relevance."""
    delivery_score = confidence["confidence_score"]
    relevance_score = round((coverage_score * 0.65) + ((accuracy_score or 0.0) * 0.35), 1)
    relevance_factor = 0.40 + (0.60 * (relevance_score / 100.0))
    return {
        **confidence,
        "confidence_score": round(delivery_score * relevance_factor, 1),
        "delivery_confidence_score": delivery_score,
        "pitch_relevance_score": relevance_score,
        "relevance_factor": round(relevance_factor, 3),
    }


def _readiness_result(overall_score: float | None, accuracy_score: float | None, coverage_score: float, accuracy_status: str) -> tuple[str, str]:
    """Delivery alone must never unlock a positive readiness label."""
    overall, accuracy = overall_score or 0.0, accuracy_score or 0.0
    if accuracy_status in {"unavailable", "no_speech", "limited_evidence"}:
        return "insufficient_evidence", "More evidence needed"
    if overall >= 80 and accuracy >= 75 and coverage_score >= 65:
        return "ready", "Pitch ready"
    if overall >= 60 and accuracy >= 60 and coverage_score >= 45:
        return "progress", "Nearly ready"
    return "practice", "Needs practice"


def _timing_analysis(words: list[TranscriptWord], events: list[TranscriptEvent], word_count: int) -> dict:
    if not words:
        return {
            "word_timing_available": False,
            "rolling_pace": [],
            "pause_durations_ms": [],
            "median_pause_ms": None,
            "natural_pause_percent": None,
            "long_pause_count": _count_pauses(events),
            "filler_words_per_minute": None,
            "pace_variation_wpm": None,
        }
    clean_words = sorted(words, key=lambda item: item.start_ms)
    start_ms, end_ms = clean_words[0].start_ms, max(item.end_ms for item in clean_words)
    duration_min = max((end_ms - start_ms) / 60000, 1 / 60)
    filler_count = sum(1 for item in clean_words if item.word.casefold().strip(".,!?") in FILLER_WORDS)
    pauses = [max(0, current.start_ms - previous.end_ms) for previous, current in zip(clean_words, clean_words[1:])]
    meaningful_pauses = sorted(pause for pause in pauses if pause >= 300)
    median_pause = meaningful_pauses[len(meaningful_pauses) // 2] if meaningful_pauses else None
    natural = sum(1 for pause in meaningful_pauses if 600 <= pause <= 1200)
    rolling = []
    window_ms = 10000
    cursor = (start_ms // window_ms) * window_ms
    while cursor <= end_ms:
        count = sum(1 for item in clean_words if cursor <= item.start_ms < cursor + window_ms)
        if count:
            rolling.append({"start_ms": cursor, "end_ms": cursor + window_ms, "wpm": round(count * 6, 1), "word_count": count})
        cursor += window_ms
    pace_values = [item["wpm"] for item in rolling]
    return {
        "word_timing_available": True,
        "word_count": len(clean_words),
        "rolling_pace": rolling,
        "pause_durations_ms": meaningful_pauses,
        "median_pause_ms": median_pause,
        "natural_pause_percent": round((natural / len(meaningful_pauses)) * 100, 1) if meaningful_pauses else None,
        "long_pause_count": sum(1 for pause in meaningful_pauses if pause > 2000),
        "filler_words_per_minute": round(filler_count / duration_min, 1),
        "pace_variation_wpm": round(max(pace_values) - min(pace_values), 1) if len(pace_values) > 1 else 0.0,
        "fastest_window_wpm": max(pace_values) if pace_values else None,
    }


def _pitch_order_analysis(transcript: str) -> dict:
    patterns = {
        "customer need": r"\b(problem|challenge|need|looking for|people who want|customer)\b",
        "value / benefit": r"\b(benefit|value|helps?|improves?|save|performance|without the clutter|easy|faster)\b",
        "product proof": r"\b(camera|battery|display|processor|ram|charging|warranty|updates?|water resistance)\b",
        "pricing": r"\b(price|pricing|cost|affordable|budget|₹|\$)\b",
        "next step": r"\b(next step|book|schedule|demo|trial|contact|follow up|another call|call again|discuss further|get started)\b",
    }
    stages = []
    for stage, pattern in patterns.items():
        match = re.search(pattern, transcript, re.IGNORECASE)
        if match:
            stages.append({"stage": stage, "position": match.start()})
    stages.sort(key=lambda item: item["position"])
    names = [item["stage"] for item in stages]
    pricing_after_value = None
    if "pricing" in names:
        pricing_after_value = "value / benefit" in names and names.index("pricing") > names.index("value / benefit")
    return {"detected_order": names, "pricing_after_value": pricing_after_value, "has_next_step": "next step" in names}


def _blink_analysis(metrics: list[FacialMetric], duration_ms: int) -> dict:
    if not metrics or duration_ms <= 0:
        return {"available": False, "blink_count": None, "blinks_per_minute": None, "experimental": True}
    blink_count = 0
    was_closed = False
    usable = 0
    for metric in sorted(metrics, key=lambda item: item.ts_offset_ms):
        blendshapes = (metric.raw or {}).get("blendshapes", {}) if isinstance(metric.raw, dict) else {}
        if not blendshapes:
            continue
        usable += 1
        blink_value = (float(blendshapes.get("eyeBlinkLeft", 0)) + float(blendshapes.get("eyeBlinkRight", 0))) / 2
        closed = blink_value >= 0.45
        if closed and not was_closed:
            blink_count += 1
        was_closed = closed
    return {
        "available": usable > 0,
        "blink_count": blink_count if usable else None,
        "blinks_per_minute": round(blink_count / max(duration_ms / 60000, 0.01), 1) if usable else None,
        "sample_count": usable,
        "experimental": True,
        "note": "Directional camera signal only; not a stress or psychological assessment.",
    }


def _friendly_coaching(timing: dict, concepts: list[dict], order: dict, blink: dict, facial: dict) -> dict:
    strengths, actions, recognition_notes = [], [], []
    exact_count = sum(1 for item in concepts if item["state"] in {"exact", "equivalent"})
    if exact_count:
        strengths.append(f"You clearly communicated {exact_count} product detail{'s' if exact_count != 1 else ''}.")
    probable = [item for item in concepts if item["state"] == "probable"]
    for item in probable[:3]:
        recognition_notes.append({
            "concept": item["text"],
            "heard": item.get("evidence"),
            "message": f"We may have heard part of “{item['text']}”. Say the specification as a short phrase and pause briefly around it.",
        })
    filler_rate = timing.get("filler_words_per_minute")
    if filler_rate is not None:
        if filler_rate <= 5:
            strengths.append("Your filler-word rate stayed within the coaching target of five per minute or fewer.")
        elif filler_rate > 12:
            actions.append("Fillers were frequent. Replace one filler at a time with a short, silent pause.")
        else:
            actions.append("A few fillers were noticeable. Pause briefly before your next product point.")
    fastest = timing.get("fastest_window_wpm")
    if fastest and fastest > 180:
        actions.append(f"Your fastest section reached about {fastest:.0f} WPM. Slow down around numbers and technical terms.")
    elif fastest and fastest <= 160:
        strengths.append("Your pace stayed within a listener-friendly range in the measured sections.")
    if timing.get("natural_pause_percent") is not None and timing["natural_pause_percent"] < 35:
        actions.append("Use more 0.6–1.2 second pauses between important ideas so specifications do not run together.")
    if order.get("pricing_after_value") is False:
        actions.append("Establish the customer value before introducing price.")
    if not order.get("has_next_step"):
        actions.append("Finish with one clear next step, such as booking a demo or follow-up call.")
    if (facial.get("gaze_score") or 100) < 50:
        actions.append("Return your face toward the camera between points; this is a camera-facing cue, not an eye-contact judgment.")
    return {"strengths": strengths[:4], "actions": actions[:5], "recognition_notes": recognition_notes, "blink_note": blink.get("note")}


def _phrase_present(text: str, phrase: str) -> bool:
    if not text or not phrase:
        return False
    concept_patterns = {
        "customer problem": r"\b(problem|challenge|pain point|need|struggle|difficulty|frustrat\w*)\b",
        "value and benefits": r"\b(benefit|advantage|value|improv\w*|save\w*|help\w*|enable\w*|performance|powerful|durab\w*|rugged|efficient|fast|advanced)\b",
        "pricing and value": r"\b(price|pricing|cost|affordab\w*|competitive price|budget|return on investment|roi)\b",
        "next step / call to action": r"\b(next step|call to action|contact|book|schedule|demo|trial|try|buy|purchase|get started|sign up)\b",
    }
    if phrase in concept_patterns:
        return bool(re.search(concept_patterns[phrase], text, re.IGNORECASE))
    if normalized_phrase_present(text, phrase):
        return True
    # Product names are often separated by a model family word (for example,
    # "ASUS TUF Gaming series ... laptops"). Treat strong token coverage as a
    # mention rather than requiring one exact contiguous phrase.
    phrase_tokens = set(normalize_match_text(phrase).split())
    text_tokens = set(normalize_match_text(text).split())
    if phrase_tokens and len(phrase_tokens & text_tokens) / len(phrase_tokens) >= 0.6:
        return True
    pattern = r"\b" + re.escape(phrase.strip().lower()) + r"\b"
    return bool(re.search(pattern, text.lower()))


def _analyze_transcript(transcript_events: list[TranscriptEvent]) -> dict:
    final_events = [event for event in transcript_events if event.is_final]
    words = re.findall(r"[a-zA-Z']+", " ".join(event.text for event in final_events).lower())
    word_count = len(words)
    evidence_word_count, excluded_evidence_word_count = count_evidence_words(words)
    filler_word_count = sum(1 for word in words if word in FILLER_WORDS)
    speech_rate_wpm = _speech_rate_wpm(final_events, word_count)
    pause_count = _count_pauses(final_events)
    repeat_phrase_count = _count_repeated_phrases(final_events)
    stammer_proxy_count = _count_stammer_proxies(final_events)

    return {
        "word_count": word_count,
        "evidence_word_count": evidence_word_count,
        "excluded_evidence_word_count": excluded_evidence_word_count,
        "filler_word_count": filler_word_count,
        "speech_rate_wpm": speech_rate_wpm,
        "pause_count": pause_count,
        "repeat_phrase_count": repeat_phrase_count,
        "stammer_proxy_count": stammer_proxy_count,
    }


def _speech_rate_wpm(events: list[TranscriptEvent], word_count: int) -> float | None:
    if not events or word_count <= 0:
        return None
    start_ms = min(event.ts_offset_ms for event in events)
    end_ms = max(event.ts_offset_ms for event in events)
    elapsed_min = max((end_ms - start_ms) / 60000, 0.01)
    return round(word_count / elapsed_min, 1)


def _count_pauses(events: list[TranscriptEvent], threshold_ms: int = 2500) -> int:
    if len(events) < 2:
        return 0
    pauses = 0
    sorted_events = sorted(events, key=lambda event: event.ts_offset_ms)
    for previous, current in zip(sorted_events, sorted_events[1:]):
        if current.ts_offset_ms - previous.ts_offset_ms >= threshold_ms:
            pauses += 1
    return pauses


def _count_repeated_phrases(events: list[TranscriptEvent]) -> int:
    text = " ".join(event.text for event in events if event.is_final).lower()
    tokens = re.findall(r"[a-zA-Z']+", text)
    if len(tokens) < 4:
        return 0

    ngrams = [" ".join(tokens[i : i + 2]) for i in range(len(tokens) - 1)]
    seen = set()
    repeats = 0
    for gram in ngrams:
        if gram in seen:
            repeats += 1
        else:
            seen.add(gram)
    return repeats


def _count_stammer_proxies(events: list[TranscriptEvent]) -> int:
    count = 0
    for event in events:
        text = event.text.lower()
        if re.search(r"\b(\w+)\s+\1\b", text):
            count += 1
        if "-" in text and re.search(r"[a-z]-\s*[a-z]", text):
            count += 1
        if re.search(r"\b(i|we|you|they|it)\s+\1\b", text):
            count += 1
    return count


def _safe_json(value):
    if isinstance(value, dict):
        return {str(key): _safe_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_safe_json(item) for item in value]
    if isinstance(value, tuple):
        return [_safe_json(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)
