"""
Core real-time loop. Client sends JSON messages over the WebSocket:
  {"type": "audio_chunk", "data": "<base64 pcm16>"}
  {"type": "video_frame", "data": "<base64 jpeg>"}
Server pushes live events back:
  {"type": "transcript", ...} {"type": "keyword_hit", ...}
  {"type": "confidence", ...} {"type": "facial", ...} {"type": "accuracy", ...}

TODO: this handler currently stubs the audio path (Deepgram wiring lives in
audio_pipeline.py / deepgram_client.py — connect them here) and samples video
frames at config.video_frame_sample_hz.
"""
import time
import uuid
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.models.db import (
    AccuracyCheck,
    FacialMetric,
    KeywordHit,
    Session as SessionModel,
    TranscriptEvent,
    async_session_maker,
)
from app.realtime.audio_pipeline import AudioPipeline
from app.realtime.video_pipeline import handle_frame
from app.config import settings

router = APIRouter()


async def _persist_transcript_event(session_id: uuid.UUID, event: dict, confidence: float | None = None):
    async with async_session_maker() as db:
        db.add(
            TranscriptEvent(
                session_id=session_id,
                text=event["text"],
                is_final=event["is_final"],
                confidence=confidence,
                ts_offset_ms=event["ts_offset_ms"],
            )
        )
        await db.commit()


async def _persist_keyword_hits(session_id: uuid.UUID, hits: list[dict], ts_offset_ms: int):
    if not hits:
        return

    async with async_session_maker() as db:
        for hit in hits:
            db.add(
                KeywordHit(
                    session_id=session_id,
                    keyword=hit["keyword"],
                    context=hit.get("context"),
                    ts_offset_ms=ts_offset_ms,
                )
            )
        await db.commit()


async def _persist_facial_metric(session_id: uuid.UUID, ts_offset_ms: int, result: dict):
    raw = result.get("raw")
    if raw is None and result.get("error"):
        raw = {"error": result["error"]}

    async with async_session_maker() as db:
        db.add(
            FacialMetric(
                session_id=session_id,
                ts_offset_ms=ts_offset_ms,
                engagement_score=result.get("engagement_score"),
                expressiveness_score=result.get("expressiveness_score"),
                gaze_proxy_score=result.get("gaze_proxy_score"),
                raw=raw,
            )
        )
        await db.commit()


async def _persist_accuracy_check(
    session_id: uuid.UUID,
    window_start_ms: int,
    window_end_ms: int,
    result: dict,
):
    async with async_session_maker() as db:
        db.add(
            AccuracyCheck(
                session_id=session_id,
                window_start_ms=window_start_ms,
                window_end_ms=window_end_ms,
                accuracy_score=result.get("accuracy_score"),
                notes=result.get("notes"),
            )
        )
        await db.commit()


async def _send_and_persist_transcript(
    websocket: WebSocket,
    session_id: uuid.UUID,
    audio_pipeline: AudioPipeline,
    text: str,
    is_final: bool,
    ts_offset_ms: int,
    confidence: float | None = None,
):
    event = audio_pipeline.on_transcript(text, is_final, ts_offset_ms)
    await websocket.send_json({"type": "transcript", **event})
    await _persist_transcript_event(session_id, event, confidence)

    if not is_final:
        return

    for hit in event.get("keyword_hits", []):
        await websocket.send_json({"type": "keyword_hit", "ts_offset_ms": ts_offset_ms, **hit})
    await _persist_keyword_hits(session_id, event.get("keyword_hits", []), ts_offset_ms)

    if "confidence" in event:
        await websocket.send_json({"type": "confidence", "ts_offset_ms": ts_offset_ms, **event["confidence"]})


async def _maybe_run_accuracy_check(
    websocket: WebSocket,
    session_id: uuid.UUID,
    audio_pipeline: AudioPipeline,
    window_start_ms: int,
    now_ms: int,
) -> int:
    result = audio_pipeline.accuracy_scorer.flush_and_check()
    if not result:
        return window_start_ms

    await websocket.send_json(
        {
            "type": "accuracy",
            "window_start_ms": window_start_ms,
            "window_end_ms": now_ms,
            **result,
        }
    )
    await _persist_accuracy_check(session_id, window_start_ms, now_ms, result)
    return now_ms


@router.websocket("/ws/session/{session_id}")
async def ws_session(websocket: WebSocket, session_id: uuid.UUID, product_id: str):
    async with async_session_maker() as db:
        session_exists = await db.scalar(select(SessionModel.id).where(SessionModel.id == session_id))
    if not session_exists:
        await websocket.close(code=1008, reason="Session not found")
        return

    await websocket.accept()
    start_ms = int(time.time() * 1000)
    audio_pipeline = AudioPipeline(product_id)
    last_frame_ts = 0
    last_accuracy_check_ms = 0
    min_frame_interval_ms = int(1000 / settings.video_frame_sample_hz)

    try:
        while True:
            msg = await websocket.receive_json()
            now_ms = int(time.time() * 1000) - start_ms

            if msg["type"] == "video_frame":
                if now_ms - last_frame_ts < min_frame_interval_ms:
                    continue  # drop frames faster than the sample rate
                last_frame_ts = now_ms
                facial_result = await handle_frame(msg["data"])
                await websocket.send_json({"type": "facial", "ts_offset_ms": now_ms, **facial_result})
                await _persist_facial_metric(session_id, now_ms, facial_result)

            elif msg["type"] == "audio_chunk":
                # TODO: forward msg["data"] into the Deepgram live connection;
                # audio_pipeline.on_transcript(...) fires from the Deepgram callback, not here
                pass

            elif msg["type"] == "transcript_test":
                await _send_and_persist_transcript(
                    websocket=websocket,
                    session_id=session_id,
                    audio_pipeline=audio_pipeline,
                    text=msg["text"],
                    is_final=msg.get("is_final", True),
                    ts_offset_ms=now_ms,
                    confidence=msg.get("confidence"),
                )

            elif msg["type"] == "force_accuracy_check":
                last_accuracy_check_ms = await _maybe_run_accuracy_check(
                    websocket,
                    session_id,
                    audio_pipeline,
                    last_accuracy_check_ms,
                    now_ms,
                )

            if now_ms - last_accuracy_check_ms >= settings.accuracy_check_interval_seconds * 1000:
                last_accuracy_check_ms = await _maybe_run_accuracy_check(
                    websocket,
                    session_id,
                    audio_pipeline,
                    last_accuracy_check_ms,
                    now_ms,
                )

    except WebSocketDisconnect:
        # TODO: persist accumulated transcript/facial/keyword events, trigger end-of-session job
        pass
