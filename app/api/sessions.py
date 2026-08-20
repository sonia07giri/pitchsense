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
    TranscriptEvent,
    async_session_maker,
)
from app.realtime.confidence_scorer import ConfidenceScorer, FILLER_WORDS
from app.services.llm_eval import check_accuracy
from app.services.semantic_matcher import score_semantic_coverage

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
    salesperson_name: str | None = None,
):
    if not pitch_topic.strip():
        raise HTTPException(status_code=400, detail="pitch_topic is required")

    async with async_session_maker() as db:
        session = SessionModel(product_id=pitch_topic.strip(), salesperson_name=salesperson_name)
        db.add(session)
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

    final_transcript = " ".join(event.text for event in transcript_events if event.is_final)
    pitch_topic = session.product_id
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

    accuracy_results = [check.accuracy_score for check in accuracy_checks if check.accuracy_score is not None]
    accuracy_notes = [check.notes for check in accuracy_checks if check.notes]
    accuracy_source = "periodic_checks"
    if not accuracy_results and final_transcript.strip():
        # A report must remain useful even if the realtime timer was interrupted
        # or the WebSocket closed before its last window was persisted.
        fallback_result = await asyncio.to_thread(check_accuracy, final_transcript, pitch_topic)
        if fallback_result.get("accuracy_score") is not None:
            accuracy_results.append(fallback_result["accuracy_score"])
        if fallback_result.get("notes"):
            accuracy_notes.append(fallback_result["notes"])
        accuracy_source = fallback_result.get("source", "report_fallback")

    accuracy_score = _average(accuracy_results)
    confidence_score = _confidence_from_events(transcript_events)
    transcription_confidence = _average(
        [event.confidence * 100 for event in transcript_events if event.is_final and event.confidence is not None]
    )
    facial_score = _average([metric.engagement_score for metric in facial_metrics if metric.engagement_score is not None])
    keyword_coverage_score = _score_from_items(len(mentioned_talking_points), len(required_talking_points))
    semantic_coverage_score = semantic_coverage["coverage_score"]
    overall_score = _weighted_overall(
        {
            "accuracy_score": accuracy_score,
            "keyword_coverage_score": max(keyword_coverage_score, semantic_coverage_score),
            "delivery_score": confidence_score,
            "facial_score": facial_score,
        }
    )

    return {
        "session": {
            "session_id": str(session.id),
            "pitch_topic": pitch_topic,
            "salesperson_name": session.salesperson_name,
            "started_at": session.started_at,
            "ended_at": session.ended_at,
        },
        "summary": {
            "final_transcript": final_transcript,
            "overall_score": overall_score,
            "accuracy_score": accuracy_score,
            "accuracy_source": accuracy_source,
            "confidence_score": confidence_score,
            "confidence_status": "final" if confidence_score is not None else "unavailable",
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
                "semantic_matches": semantic_coverage["matches"],
            },
            "accuracy_notes": accuracy_notes,
            "word_count": transcript_analysis["word_count"],
            "filler_word_count": transcript_analysis["filler_word_count"],
            "pause_count": transcript_analysis["pause_count"],
            "repeat_phrase_count": transcript_analysis["repeat_phrase_count"],
            "stammer_proxy_count": transcript_analysis["stammer_proxy_count"],
            "speech_rate_wpm": transcript_analysis["speech_rate_wpm"],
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


def _confidence_from_events(events: list[TranscriptEvent]) -> float | None:
    """Rebuild the 0-100 delivery confidence score from final utterances."""
    final_events = sorted(
        (event for event in events if event.is_final and event.text.strip()),
        key=lambda event: event.ts_offset_ms,
    )
    if not final_events:
        return None

    scorer = ConfidenceScorer()
    result = None
    for event in final_events:
        result = scorer.score_chunk(event.text, event.ts_offset_ms)
    return result["confidence_score"] if result else None


def _score_from_items(value: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round(min(100.0, (value / total) * 100), 1)


def _weighted_overall(summary: dict) -> float | None:
    components: list[tuple[float, float]] = []

    if summary.get("accuracy_score") is not None:
        components.append((summary["accuracy_score"], 0.45))
    if summary.get("keyword_coverage_score") is not None:
        components.append((summary["keyword_coverage_score"], 0.25))
    if summary.get("delivery_score") is not None:
        components.append((summary["delivery_score"], 0.20))
    if summary.get("facial_score") is not None:
        components.append((summary["facial_score"], 0.10))

    if not components:
        return None

    total_weight = sum(weight for _, weight in components)
    return round(sum(score * weight for score, weight in components) / total_weight, 1)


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
    # Product names are often separated by a model family word (for example,
    # "ASUS TUF Gaming series ... laptops"). Treat strong token coverage as a
    # mention rather than requiring one exact contiguous phrase.
    phrase_tokens = set(re.findall(r"[a-zA-Z0-9]+", phrase.lower()))
    text_tokens = set(re.findall(r"[a-zA-Z0-9]+", text.lower()))
    if phrase_tokens and len(phrase_tokens & text_tokens) / len(phrase_tokens) >= 0.6:
        return True
    pattern = r"\b" + re.escape(phrase.strip().lower()) + r"\b"
    return bool(re.search(pattern, text.lower()))


def _analyze_transcript(transcript_events: list[TranscriptEvent]) -> dict:
    final_events = [event for event in transcript_events if event.is_final]
    words = re.findall(r"[a-zA-Z']+", " ".join(event.text for event in final_events).lower())
    word_count = len(words)
    filler_word_count = sum(1 for word in words if word in FILLER_WORDS)
    speech_rate_wpm = _speech_rate_wpm(final_events, word_count)
    pause_count = _count_pauses(final_events)
    repeat_phrase_count = _count_repeated_phrases(final_events)
    stammer_proxy_count = _count_stammer_proxies(final_events)

    return {
        "word_count": word_count,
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
