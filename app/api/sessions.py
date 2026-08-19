import uuid
from datetime import datetime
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
from app.services.product_kb import PRODUCTS, get_product

router = APIRouter(prefix="/sessions", tags=["sessions"])
health_router = APIRouter(tags=["debug"])


@health_router.get("/health")
async def health():
    return {"status": "ok"}


@health_router.get("/products")
async def list_products():
    return [
        {
            "product_id": product_id,
            "display_name": product["display_name"],
            "keywords": product["keywords"],
            "facts": product["facts"],
        }
        for product_id, product in PRODUCTS.items()
    ]


@router.post("/")
async def create_session(product_id: str, salesperson_name: str | None = None):
    try:
        get_product(product_id)  # validates product_id exists
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))

    async with async_session_maker() as db:
        session = SessionModel(product_id=product_id, salesperson_name=salesperson_name)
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
    product = get_product(session.product_id)
    mentioned_keywords = sorted({hit.keyword for hit in keyword_hits})
    missing_keywords = [keyword for keyword in product["keywords"] if keyword not in mentioned_keywords]

    return {
        "session": {
            "session_id": str(session.id),
            "product_id": session.product_id,
            "salesperson_name": session.salesperson_name,
            "started_at": session.started_at,
            "ended_at": session.ended_at,
        },
        "summary": {
            "final_transcript": final_transcript,
            "keyword_coverage": {
                "mentioned": mentioned_keywords,
                "missing": missing_keywords,
                "score": round(len(mentioned_keywords) / max(len(product["keywords"]), 1) * 100, 1),
            },
            "average_accuracy_score": _average(
                [check.accuracy_score for check in accuracy_checks if check.accuracy_score is not None]
            ),
            "average_engagement_score": _average(
                [metric.engagement_score for metric in facial_metrics if metric.engagement_score is not None]
            ),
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
                    "raw": metric.raw,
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


def _average(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 1)
